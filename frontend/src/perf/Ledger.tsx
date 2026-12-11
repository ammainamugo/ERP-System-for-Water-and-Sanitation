import { Fragment, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { del, download, post, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { compact, dateTime, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { MONTHS, user } from "./common";

type Meta = {
  fys: { fy: number; label: string; months: Record<string, string>; detail?: Record<string, Record<string, string>>; last_month: number | null; audited_prior: boolean }[];
  default_fy: number; frameworks: any[]; accounts: { n: number; unmapped: number; no_budget: number };
};

const fyLabel = (fy: number) => `${fy}/${String(fy + 1).slice(2)}`;
const monthDate = (fy: number, i: number) => `${MONTHS[i]} ${i < 6 ? fy : fy + 1}`;
const LEVEL: Record<string, string> = { ok: "ok", warn: "warn", error: "bad", info: "note" };

export default function Ledger() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "stmt";
  const meta = useApi<Meta>("/gl/meta", []);
  const m = meta.data;
  const fy = Number(sp.get("fy") ?? m?.default_fy ?? 0) || undefined;
  const set = (k: Record<string, any>) => {
    const n = new URLSearchParams(sp);
    Object.entries(k).forEach(([a, b]) => (b === null || b === undefined || b === "" ? n.delete(a) : n.set(a, String(b))));
    setSp(n, { replace: true });
  };
  return (
    <>
      <PageHeader title="Ledger & PSASB statements"
        sub={<>Upload the trial balance from the ERP each month. Mapped accounts update budget monitoring and give the
          statements in the PSASB template in force: profit or loss, financial position, cash flows, comparison of budget and
          actual, and notes. When PSASB issues a new template, load it under Reporting templates; the mapping carries over.</>} />
      <Tabs tabs={[["stmt", "PSASB statements"], ["tb", "Trial balance uploads"], ["coa", "Chart of accounts & mapping"],
        ["rev", "Revenue: billing vs ledger"], ["rf", "Reporting templates"], ["aud", "Audited figures"], ["jnl", "Adjusting journals"]]}
        value={tab} onChange={(t) => set({ tab: t })} />
      <ErrorBox error={meta.error} />
      {!m ? <Loading /> : (
        <>
          {tab === "stmt" && <StatementsTab m={m} fy={fy} sp={sp} set={set} />}
          {tab === "tb" && <Uploads m={m} fy={sp.get("fy") ? fy : undefined} setFy={(y?: number) => set({ fy: y ?? null })} onDone={meta.reload} go={(t: string, extra?: Record<string, any>) => set({ tab: t, ...(extra ?? {}) })} />}
          {tab === "coa" && <Accounts fy={fy} onDone={meta.reload} initialOnly={sp.get("only") ?? ""} />}
          {tab === "rf" && <Templates onDone={meta.reload} />}
          {tab === "rev" && <RevenueRecon m={m} fy={fy} setFy={(y: number) => set({ fy: y })} />}
          {tab === "aud" && <Audited m={m} />}
          {tab === "jnl" && <Journals m={m} fy={fy} />}
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------------ statements
function StatementsTab({ m, fy, sp, set }: { m: Meta; fy?: number; sp: URLSearchParams; set: (k: Record<string, any>) => void }) {
  const y = m.fys.find((x) => x.fy === fy) ?? m.fys[m.fys.length - 1];
  const loaded = y ? Object.keys(y.months).map((l) => MONTHS.indexOf(l)) : [];
  const upto = sp.get("upto") !== null ? Number(sp.get("upto")) : y?.last_month ?? undefined;
  const kind = sp.get("kind") ?? (upto === 11 ? "ANNUAL" : "QUARTERLY");
  const [sub, setSub] = useState("sofp");
  const source = sp.get("source") ?? "bc";
  const q = qs({ fy: y?.fy, upto, kind, source: source === "erp" ? "erp" : undefined });
  const d = useApi<any>(y ? `/gl/statements?${q}` : null, [q]);
  const [drill, setDrill] = useState<{ key: string; label: string; value: number } | null>(null);
  if (!y) return <div className="card info">No trial balance has been loaded yet. Start under <b>Trial balance uploads</b>.</div>;
  const s = d.data;
  return (
    <>
      <div className="card filters"><div className="filter-row">
        <label className="f">Financial year
          <select value={y.fy} onChange={(e) => set({ fy: e.target.value, upto: null })}>
            {m.fys.map((x) => <option key={x.fy} value={x.fy}>FY {x.label}</option>)}
          </select></label>
        <label className="f">Period ended
          <select value={upto} onChange={(e) => set({ upto: e.target.value })}>
            {loaded.map((i) => <option key={i} value={i}>{monthDate(y.fy, i)}{i % 3 === 2 ? `  (Q${i / 3 + 1 | 0}${i === 11 ? ", year" : ""})` : ""}
              {y.months[MONTHS[i]] === "estimated" ? " - estimated" : ""}</option>)}
          </select></label>
        <label className="f">Template
          <select value={kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="QUARTERLY">Quarterly</option><option value="ANNUAL">Annual</option>
          </select></label>
        <label className="f">Ledger
          <select value={source} onChange={(e) => set({ source: e.target.value === "erp" ? "erp" : null })}>
            <option value="bc">Business Central trial balance</option><option value="erp">ERP ledger (v4.18)</option>
          </select></label>
        <span className="spacer" />
        <button onClick={() => download(`/gl/statements/export?${q}`)}><Icon name="download" size={15} /> Export Excel (with linking TB)</button>
      </div></div>
      <ErrorBox error={d.error} />
      {!s ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Total revenue" value={compact(row(s.sopl, "TOTAL_REVENUE")?.value)} />
            <Stat label="Profit / (loss)" value={compact(row(s.sopl, "BEFORE_TAX")?.value)}
              tone={(row(s.sopl, "BEFORE_TAX")?.value ?? 0) < 0 ? "bad" : "ok"} />
            <Stat label="Total assets" value={compact(row(s.sofp, "TOTAL_ASSETS")?.value)} />
            <Stat label="Cash and bank" value={compact(row(s.sofp, "BANK_AND_CASH")?.value)} />
          </div>
          <div className="card" style={{ padding: "8px 14px" }}>
            <div className="muted" style={{ fontSize: 12.5 }}>
              {s.period_label} · {s.framework.name} ({s.framework.code}) · balance sheet {s.basis === "anchored"
                ? <>= audited 30 June {s.fy} + movements this year</> : "from ledger balances"} · comparative: {s.prior_basis}</div>
            {s.checks.map((c: any, i: number) => <div key={i} style={{ marginTop: 6 }}>
              <span className={`badge ${LEVEL[c.level]}`}>{c.level === "ok" ? "OK" : c.level}</span> <span style={{ fontSize: 13 }}>{c.text}</span></div>)}
          </div>
          <Tabs tabs={[["sofp", "Financial position"], ["sopl", "Profit or loss"], ["soce", "Changes in equity"], ["socf", "Cash flows"], ["bud", "Budget vs actual"],
            ["notes", "Notes"], ["unm", `Unmapped (${s.unmapped.length})`]]} value={sub} onChange={setSub} />
          {(sub === "sofp" || sub === "sopl") && <Stmt s={s} rows={s[sub]} sub={sub} onDrill={setDrill} />}
          {sub === "soce" && <Equity e={s.soce} />}
          {sub === "socf" && <CashFlows s={s} />}
          {sub === "bud" && <BudgetVs b={s.budget} />}
          {sub === "notes" && <Notes s={s} onDrill={setDrill} />}
          {sub === "unm" && <Unmapped rows={s.unmapped} />}
          {drill && <AccountsModal d={drill} rows={s.drill[drill.key] ?? []} onClose={() => setDrill(null)} />}
        </>
      )}
    </>
  );
}

const row = (rows: any[], w: string) => rows?.find((r: any) => r.key.includes(w) && r.kind !== "HEADING");

function Stmt({ s, rows, sub, onDrill }: { s: any; rows: any[]; sub: string; onDrill: (d: any) => void }) {
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [all, setAll] = useState(false);
  const notes = useMemo(() => Object.fromEntries(s.notes.map((n: any) => [n.key, n])), [s]);
  const hasAud = rows.some((r) => r.audited !== null && r.audited !== undefined);
  const toggle = (k: string) => { const n = new Set(open); n.has(k) ? n.delete(k) : n.add(k); setOpen(n); };
  const noteKeys = rows.filter((r) => notes[r.key]?.rows?.some((x: any) => Math.abs(x.value) > 0.5)).map((r) => r.key);
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><span className="muted small-note">Click ▸ to open a line's note; click a figure to see the accounts behind it.</span>
        <span className="spacer" />
        <label className="muted small-note" style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show lines without figures</label>
        <button className="ghost small" onClick={() => setOpen(open.size ? new Set() : new Set(noteKeys))}>
          <Icon name="chevron" size={13} /> {open.size ? "Collapse all" : "Expand all notes"}</button></div>
      <div className="tbl-wrap"><table className="stmt">
        <thead><tr><th className="l">Kshs</th><th>Note</th><th>{s.period_label}</th>
          <th>{sub === "sofp" ? `30 June ${s.fy} (audited)` : s.prior_basis}</th>{hasAud && <th>Audited {s.fy_label}</th>}</tr></thead>
        <tbody>
          {rows.map((r) => {
            const nt = notes[r.key];
            const has = nt?.rows?.some((x: any) => Math.abs(x.value) > 0.5);
            const on = open.has(r.key);
            if (r.kind === "HEADING") return <tr key={r.key} className="section"><td className="l" colSpan={hasAud ? 5 : 4}>{r.label}</td></tr>;
            if (!all && r.kind === "LINE" && !r.value && !r.prior && !r.audited) return null;
            return (
              <Fragment key={r.key}>
                <tr className={r.kind === "TOTAL" ? "total" : ""}>
                  <td className="l tree-label">
                    <span className={`chev ${on ? "on" : ""}`} style={{ visibility: has ? "visible" : "hidden", cursor: "pointer", display: "inline-block", width: 16 }}
                      onClick={() => toggle(r.key)}>{on ? "▾" : "▸"}</span>
                    <span onClick={() => has && toggle(r.key)} className={has ? "tree-toggle" : ""}>{r.label}</span>
                    {r.entity && <span className="badge note" style={{ marginLeft: 6 }} title="Line NAIVAWASCO reports that the PSASB template does not list">entity</span>}
                  </td>
                  <td>{r.note_ref ?? ""}</td>
                  <td>{r.accounts && r.kind === "LINE" ? <button className="fig" onClick={() => onDrill(r)}>{n0(r.value)}</button> : n0(r.value)}</td>
                  <td>{n0(r.prior)}</td>
                  {hasAud && <td className={r.audited !== null && r.audited !== undefined && Math.abs(r.audited - r.value) > 1 ? "warn-cell" : ""}>
                    {r.audited === null || r.audited === undefined ? "" : n0(r.audited)}</td>}
                </tr>
                {on && nt.rows.filter((x: any) => Math.abs(x.value) > 0.005).map((x: any) => (
                  <tr key={x.key} className="tree-child">
                    <td className="l tree-label" style={{ paddingLeft: 38 }}>{x.label}{x.reconciling && <span className="muted"> *</span>}</td><td />
                    <td>{s.drill[x.key]?.length ? <button className="fig" onClick={() => onDrill({ key: x.key, label: x.label, value: x.value })}>{n0(x.value)}</button> : n0(x.value)}</td>
                    <td /> {hasAud && <td />}
                  </tr>))}
              </Fragment>);
          })}
        </tbody>
      </table></div>
      {sub === "sofp" && s.basis === "anchored" && <p className="muted small-note" style={{ padding: "0 12px 10px" }}>* Notes list the ledger balances of the
        mapped accounts; the reconciling row is the part of the audited opening balance that is not in the ERP ledger (accounts the
        export left out, audit adjustments not posted).</p>}
    </div>);
}

function AccountsModal({ d, rows, onClose }: { d: any; rows: any[]; onClose: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  const hasBal = rows.some((r) => r.balance !== undefined);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide drill" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1 }}><div className="crumbs"><b>{d.label}</b></div>
            <h2 style={{ margin: "4px 0 0" }}>{n0(d.value)}</h2></div>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <div className="tbl-wrap" style={{ maxHeight: "60vh" }}><table>
          <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Via note line</th><th>Amount</th>
            {hasBal && <th>Movement this year</th>}{hasBal && <th>Ledger balance</th>}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>
            <td className="l">{r.account_no}</td><td className="l">{r.name}</td><td className="l muted">{r.via ?? ""}</td>
            <td className="b">{n0(r.amount)}</td>
            {hasBal && <td>{r.movement === undefined ? "" : n0(r.movement)}</td>}{hasBal && <td>{r.balance === undefined ? "" : n0(r.balance)}</td>}</tr>)}
            <tr className="total"><td className="l" colSpan={3}>Total</td><td>{n0(rows.reduce((a, r) => a + (r.amount ?? 0), 0))}</td>{hasBal && <><td /><td /></>}</tr>
          </tbody></table></div>
      </div>
    </div>);
}

function Equity({ e }: { e: any }) {
  return (
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="stmt">
      <thead><tr><th className="l">Kshs</th>{e.columns.map((c: any) => <th key={c.key}>{c.label}</th>)}<th>Total</th></tr></thead>
      <tbody>{e.rows.map((r: any, i: number) => <tr key={i} className={i === e.rows.length - 1 ? "total" : ""}>
        <td className="l">{r.label}</td>{r.values.map((v: number, j: number) => <td key={j}>{n0(v)}</td>)}<td className="b">{n0(r.total)}</td></tr>)}</tbody>
    </table></div>
      <p className="muted small-note" style={{ padding: "0 12px 10px" }}>Opening balances are the audited figures; other movements are the changes in the
        equity accounts during the period (mainly capital grants).</p></div>);
}

function CashFlows({ s }: { s: any }) {
  const c = s.socf;
  return (
    <div className="grid g2">
      <div className="card" style={{ padding: 0, minWidth: 0 }}><div className="drill-bar"><b>PSASB layout (direct method)</b></div>
        <div className="tbl-wrap"><table className="stmt"><tbody>
          {c.rows.map((r: any) => r.kind === "HEADING" ? <tr key={r.key} className="section"><td className="l" colSpan={2}>{r.label}</td></tr> :
            <tr key={r.key} className={r.kind === "TOTAL" ? "total" : ""}><td className="l">{r.label}</td><td>{n0(r.value)}</td></tr>)}
          <tr><td className="l muted">Cash per financial position</td><td className="muted">{n0(c.closing_cash)}</td></tr>
          {Math.abs(c.difference) > 1 && <tr><td className="l warn-cell">Not explained by the classified movements</td><td className="warn-cell">{n0(c.difference)}</td></tr>}
        </tbody></table></div></div>
      <div className="card" style={{ padding: 0, minWidth: 0 }}><div className="drill-bar"><b>Indirect method reconciliation</b></div>
        <div className="tbl-wrap"><table className="stmt"><tbody>
          {c.indirect.map((r: any, i: number) => <tr key={i} className={/^Net cash from|in cash$|at the end/.test(r.label) ? "total" : ""}>
            <td className="l" style={{ whiteSpace: "normal" }}>{r.label}</td><td>{n0(r.value)}</td></tr>)}
        </tbody></table></div>
        <p className="muted small-note" style={{ padding: "0 12px 10px" }}>{c.note}</p></div>
    </div>);
}

function BudgetVs({ b }: { b: any }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!b.rows?.length) return <div className="card info">{b.note}</div>;
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><span className="muted small-note">Budget: {b.version}{b.original_version !== b.version ? ` (original: ${b.original_version})` : ""}. {b.note}</span></div>
      <div className="tbl-wrap"><table className="stmt">
        <thead><tr><th className="l">Kshs</th><th>Original budget</th><th>Adjustments</th><th>Final budget</th><th>Budget to date</th>
          <th>Actual to date</th><th>Performance difference</th><th>% utilisation</th></tr></thead>
        <tbody>{b.rows.map((r: any) => r.kind === "HEADING" ? <tr key={r.key} className="section"><td className="l" colSpan={8}>{r.label}</td></tr> : (
          <Fragment key={r.key}>
            <tr className={r.kind === "TOTAL" ? "total" : ""}>
              <td className="l">{r.lines?.length ? <button className="linkish" onClick={() => setOpen(open === r.key ? null : r.key)}>{open === r.key ? "▾" : "▸"} {r.label}</button> : r.label}</td>
              <td>{n0(r.original)}</td><td>{n0(r.adjustments)}</td><td>{n0(r.final)}</td><td>{n0(r.ytd_budget)}</td><td className="b">{n0(r.actual)}</td>
              <td>{n0(r.difference)}</td><td>{r.utilisation === null ? "–" : `${Math.round(r.utilisation * 100)}%`}</td></tr>
            {open === r.key && r.lines.map((l: any) => <tr key={l.code} className="tree-child">
              <td className="l" style={{ paddingLeft: 30 }}>{l.code} · {l.name}</td><td /><td /><td>{n0(l.final)}</td><td>{n0(l.ytd_budget)}</td>
              <td>{n0(l.actual)}</td><td>{n0(l.final - l.actual)}</td><td>{l.final ? `${Math.round(l.actual / l.final * 100)}%` : "–"}</td></tr>)}
          </Fragment>))}</tbody>
      </table></div>
    </div>);
}

function Notes({ s, onDrill }: { s: any; onDrill: (d: any) => void }) {
  const shown = s.notes.filter((n: any) => n.rows.some((x: any) => Math.abs(x.value) > 0.5));
  return (
    <div className="grid g2">
      {shown.map((n: any) => (
        <div key={n.key} className="card" style={{ padding: 0 }}>
          <div className="drill-bar"><b>{n.note_ref ? `${n.note_ref}. ` : ""}{n.label}</b></div>
          <table className="stmt"><tbody>
            {n.rows.filter((x: any) => Math.abs(x.value) > 0.005).map((x: any) => <tr key={x.key}>
              <td className="l">{x.label}{x.entity && !x.reconciling && <span className="badge note" style={{ marginLeft: 6 }}>entity</span>}</td>
              <td>{s.drill[x.key]?.length ? <button className="fig" onClick={() => onDrill({ key: x.key, label: x.label, value: x.value })}>{n0(x.value)}</button> : n0(x.value)}</td></tr>)}
            <tr className="total"><td className="l">Total</td><td>{n0(n.total)}</td></tr>
          </tbody></table>
        </div>))}
    </div>);
}

function Unmapped({ rows }: { rows: any[] }) {
  if (!rows.length) return <div className="card info">Every account with figures is mapped to a line of this template.</div>;
  return (
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
      <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Class</th><th>Movement</th><th>Balance</th><th className="l">Mapped to (other template)</th></tr></thead>
      <tbody>{rows.map((r) => <tr key={r.account_no}><td className="l">{r.account_no}</td><td className="l">{r.name}</td><td className="l">{r.class}</td>
        <td>{n0(r.movement)}</td><td>{n0(r.balance)}</td><td className="l muted">{r.mapped_to ?? "–"}</td></tr>)}</tbody>
    </table></div></div>);
}

// ------------------------------------------------------------------ uploads
function Uploads({ m, fy, setFy, onDone, go }: { m: Meta; fy?: number; setFy: (y?: number) => void; onDone: () => void; go: (t: string, extra?: Record<string, any>) => void }) {
  const d = useApi<any[]>(`/gl/uploads?${qs({ fy })}`, [fy]);
  const [rec, setRec] = useState<{ id: number; code?: string } | null>(null);
  const notify = useNotify();
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [tfy, setTfy] = useState<number>(fy ?? m.default_fy);
  const upload = () => {
    const inp = document.createElement("input");
    inp.type = "file";
    inp.accept = ".xlsx";
    inp.onchange = async () => {
      const f = inp.files?.[0];
      if (!f) return;
      const fd = new FormData();
      fd.append("file", f);
      fd.append("by", user.get());
      setBusy(true);
      try {
        const r: any = await post("/gl/uploads", fd);
        setRes(r);
        notify({ tone: r.checks.some((c: any) => c.level === "error") ? "warning" : "success",
          title: `${f.name}: ${r.accounts} accounts, ${new Date(r.period_from).toLocaleDateString("en-GB")} to ${new Date(r.period_to).toLocaleDateString("en-GB")}`,
          text: `Budget monitoring: ${r.budget?.figures ?? 0} monthly figure(s) updated on ${r.budget?.lines ?? 0} line(s).` });
        d.reload();
        onDone();
      } catch (e: any) {
        notify({ tone: "error", title: "Upload failed", text: e.message });
      } finally { setBusy(false); }
    };
    inp.click();
  };
  const remove = async (u: any) => {
    if (!confirm(`Remove ${u.filename}? Its months are taken out of the ledger and budget monitoring.`)) return;
    await del(`/gl/uploads/${u.id}`);
    d.reload();
    onDone();
  };
  return (
    <>
      <div className="grid g2">
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Upload a trial balance</h3>
          <p className="muted" style={{ fontSize: 13 }}>Accepted: Business Central <b>Trial Balance</b> (one period or year to date),
            <b> Trial Balance by Period</b>, or the template below. Load last year's closing trial balance first, then each month of this year.</p>
          <button id="gl-upload-btn" onClick={upload} disabled={busy}><Icon name="upload" size={15} /> {busy ? "Reading…" : "Upload trial balance (.xlsx)"}</button>
          <div style={{ marginTop: 14, display: "flex", gap: 8, alignItems: "center" }}>
            <select value={tfy} onChange={(e) => setTfy(Number(e.target.value))}>
              {[...new Set([...m.fys.map((x) => x.fy), m.default_fy, m.default_fy + 1])].sort().map((y) => <option key={y} value={y}>FY {fyLabel(y)}</option>)}
            </select>
            <button className="secondary" onClick={() => download(`/gl/template?fy=${tfy}`)}><Icon name="download" size={15} /> Monthly template</button>
          </div>
        </div>
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Export settings in Business Central</h3>
          <ol style={{ fontSize: 13, paddingLeft: 18, margin: 0, lineHeight: 1.6 }}>
            <li>Report <b>Trial Balance by Period</b> (best: every month in one file), or <b>Trial Balance</b>.</li>
            <li>Date filter: <b>1 July</b> to the month end (e.g. 01/07/26..31/10/26).</li>
            <li><b>Remove the "Net Change &lt;&gt; 0" filter</b>, so that accounts without movement are included.</li>
            <li>Show all accounts, including totals (totals are recognised and skipped).</li>
            <li>Send to <b>Excel</b> and upload the file unchanged.</li>
          </ol>
          <p className="muted small-note">A year-to-date trial balance gives exact year-to-date figures; monthly figures are exact only when each
            month is loaded, otherwise the months not loaded are an even split (marked estimated).</p>
        </div>
      </div>
      {res && <div className="card"><b>Last upload</b>{res.checks.map((c: any, i: number) => <div key={i} style={{ marginTop: 6, fontSize: 13 }}>
        <span className={`badge ${LEVEL[c.level]}`}>{c.level}</span> {c.text}</div>)}</div>}
      <div className="card filters"><div className="filter-row">
        <label className="f">Financial year<select value={fy ?? ""} onChange={(e) => setFy(e.target.value ? Number(e.target.value) : undefined)}>
          <option value="">All years</option>{m.fys.map((y) => <option key={y.fy} value={y.fy}>FY {y.label}</option>)}</select></label>
      </div></div>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>Months loaded</h3>
        <p className="muted small-note" style={{ marginTop: -6 }}>Each month: <b>I</b> income, <b>E</b> expenses, <b>B</b> balance sheet - green = exact monthly figures,
          amber = even split of a year-to-date file (estimated). ✓ = all exact.</p>
        <table><thead><tr><th className="l">Year</th>{MONTHS.map((x) => <th key={x}>{x}</th>)}<th>Audited prior year</th></tr></thead>
          <tbody>{m.fys.filter((y) => !fy || y.fy === fy).map((y) => <tr key={y.fy}><td className="l">FY {y.label}</td>
            {MONTHS.map((x) => {
              const dd = y.detail?.[x];
              if (!y.months[x]) return <td key={x} />;
              if (y.months[x] === "actual") return <td key={x}><span className="badge ok">✓</span></td>;
              return <td key={x} style={{ whiteSpace: "nowrap" }}>{(["income", "expense", "bs"] as const).map((g, i) => dd?.[g] &&
                <span key={g} className={`badge ${dd[g] === "actual" ? "ok" : "warn"}`} style={{ padding: "1px 4px", marginRight: 2 }}
                  title={`${["Income", "Expenses", "Balance sheet"][i]}: ${dd[g] === "actual" ? "exact monthly figures" : "estimated (even split of a year-to-date file)"}`}>{"IEB"[i]}</span>)}</td>;
            })}
            <td>{y.audited_prior ? <span className="badge ok">yes</span> : <span className="badge warn">no</span>}</td></tr>)}</tbody></table>
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">File</th><th className="l">Format</th><th className="l">Period</th><th>Accounts</th><th className="l">Checks</th><th className="l">Uploaded</th><th /></tr></thead>
        <tbody>{(d.data ?? []).map((u) => <tr key={u.id}>
          <td className="l">{u.filename}<div className="muted" style={{ fontSize: 11.5 }}>FY {fyLabel(u.fy)}</div></td><td className="l">{u.format}{u.basis ? ` · ${u.basis}` : ""}</td>
          <td className="l">{new Date(u.period_from).toLocaleDateString("en-GB")} – {new Date(u.period_to).toLocaleDateString("en-GB")}</td>
          <td>{u.accounts}</td>
          <td className="l" style={{ whiteSpace: "normal", minWidth: 280, lineHeight: 2 }}>{(u.checks ?? []).filter((c: any) => c.level !== "ok").map((c: any, i: number) =>
            <button key={i} className={`badge ${LEVEL[c.level]} badge-btn`} title={`${c.text}\n\nClick to reconcile`} style={{ marginRight: 4 }}
              onClick={() => setRec({ id: u.id, code: c.code })}>{c.short ?? (c.code ? CHECK_NAME[c.code] ?? c.level : c.level)}</button>)}
            {(u.checks ?? []).every((c: any) => c.level === "ok") && <span className="badge ok">all checks pass</span>}
            <button className="linkish" style={{ marginLeft: 6, fontSize: 12 }} onClick={() => setRec({ id: u.id })}>Reconcile ›</button></td>
          <td className="l">{dateTime(u.uploaded_at)} {u.uploaded_by ? `· ${u.uploaded_by}` : ""}</td>
          <td><button className="ghost small" onClick={() => remove(u)}>Remove</button></td></tr>)}</tbody>
      </table></div></div>
      {rec && <Reconcile id={rec.id} code={rec.code} go={go} onClose={() => setRec(null)} onChanged={() => { d.reload(); onDone(); }}
        onReplaced={(id) => setRec({ id })} />}
    </>);
}

const CHECK_NAME: Record<string, string> = { EXPORT: "export filters", CONTROL: "accounts missing", SCOPE: "filtered file", READ: "rows not read", DRCR: "debits ≠ credits", BALANCE: "balances ≠ 0",
  OPENING: "opening differs", NEW: "new accounts", ESTIMATED: "estimated months" };

function Reconcile({ id, code, go, onClose, onChanged, onReplaced }: { id: number; code?: string; go: (t: string, extra?: Record<string, any>) => void;
  onClose: () => void; onChanged: () => void; onReplaced: (id: number) => void }) {
  const d = useApi<any>(`/gl/uploads/${id}/reconcile`, [id]);
  const notify = useNotify();
  const [kinds, setKinds] = useState<Record<string, string>>({});
  const [showAll, setShowAll] = useState(false);
  const [sel, setSel] = useState<Set<string>>(new Set());
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  useEffect(() => {
    if (d.data && code) setTimeout(() => document.getElementById(`rec-${code}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
  }, [d.data, code]);
  const run = async (f: () => Promise<any>, ok: string) => {
    try { const r = await f(); notify({ tone: "success", title: ok }); onChanged(); if (r?.id && r.id !== id) onReplaced(r.id); else d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const x = d.data;
  const sec = (c: string) => x?.sections.find((s: any) => s.code === c);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide drill" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" style={{ maxHeight: "92vh", overflow: "auto", paddingTop: 0 }}>
        <div className="modal-head" style={{ position: "sticky", top: 0, background: "#fff", zIndex: 2, paddingTop: 16, paddingBottom: 10, borderBottom: "1px solid #eef1f5" }}>
          <div style={{ flex: 1 }}><div className="crumbs"><b>Reconcile upload</b></div>
            {x && <h2 style={{ margin: "4px 0 0", fontSize: 18 }}>{x.upload.filename}
              <span className="muted" style={{ fontWeight: 400, fontSize: 13, marginLeft: 8 }}>{x.upload.format} · {new Date(x.upload.period_from).toLocaleDateString("en-GB")} – {new Date(x.upload.period_to).toLocaleDateString("en-GB")} · FY {x.fy_label}</span></h2>}
          </div>
          {x?.can_reapply && <button className="secondary" onClick={() => run(() => post(`/gl/uploads/${id}/reapply`, { by: user.get() }), "File loaded again from its stored rows")}>Re-apply</button>}
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={d.error} />
        {!x ? <Loading /> : x.sections.map((s: any) => (
          <div key={s.code} id={`rec-${s.code}`} className="card" style={{ marginTop: 12, borderLeft: `4px solid ${s.level === "ok" ? "#12805c" : s.level === "error" ? "#c0392b" : "#b7791f"}`,
            boxShadow: s.code === code ? "0 0 0 2px #0f6f72" : undefined }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <span className={`badge ${LEVEL[s.level]}`}>{s.level === "ok" ? "OK" : s.level}</span><b>{s.title}</b></div>
            <p style={{ fontSize: 13, margin: "6px 0 8px" }}>{s.text}</p>

            {s.code === "READ" && <>
              {s.skipped?.length > 0 && <>
                <b style={{ fontSize: 13 }}>Rows with figures that were not read as accounts</b>
                <div className="tbl-wrap" style={{ maxHeight: 220 }}><table><thead><tr><th className="l">Row</th><th className="l">Text</th><th className="l">Figures</th></tr></thead>
                  <tbody>{s.skipped.map((r: any) => <tr key={r.row}><td className="l">{r.row}</td><td className="l">{r.text || "–"}</td>
                    <td className="l">{r.figures.map((f: number) => n0(f)).join(" · ")}</td></tr>)}</tbody></table></div>
                <p className="muted small-note">An account row is read when the first column holds the account number (alone, or followed by the name).
                  If these are accounts, export the report with the No. column, or use the Monthly template.</p></>}
              <div style={{ display: "flex", alignItems: "center", gap: 10, margin: "8px 0" }}>
                <b style={{ fontSize: 13 }}>How each row was read</b>
                <label className="muted small-note"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show accounts too (not only totals and headings)</label>
                <span className="spacer" />
                {Object.keys(kinds).length > 0 && <button className="small" onClick={() => run(() => post(`/gl/uploads/${id}/kinds`, { changes: kinds, by: user.get() }), `${Object.keys(kinds).length} row(s) corrected and the file loaded again`).then(() => setKinds({}))}>
                  Apply {Object.keys(kinds).length} change(s) and reload</button>}
              </div>
              <div className="tbl-wrap" style={{ maxHeight: 320 }}><table>
                <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Read as</th>{s.columns.map((c: any) => <th key={c.key}>{c.label}</th>)}</tr></thead>
                <tbody>{s.rows.filter((r: any) => showAll || r.kind !== "POSTING" || kinds[r.no]).map((r: any) => (
                  <tr key={r.no} className={r.kind === "TOTAL" ? "total" : ""}>
                    <td className="l">{r.no}</td><td className="l" style={{ paddingLeft: 8 + r.indent * 3 }}>{r.name}</td>
                    <td className="l"><select value={kinds[r.no] ?? r.kind} onChange={(e) => setKinds({ ...kinds, [r.no]: e.target.value })}>
                      <option value="POSTING">account</option><option value="TOTAL">total (skip)</option><option value="HEADING">heading (skip)</option></select></td>
                    {s.columns.map((c: any) => <td key={c.key}>{r.values[c.key] === null || r.values[c.key] === undefined ? "" : n0(r.values[c.key])}</td>)}</tr>))}</tbody>
              </table></div></>}

            {s.code === "EXPORT" && s.level !== "ok" && <div className="grid g2">
              <table><thead><tr><th className="l">Filter in the file heading</th><th className="l">Effect</th></tr></thead><tbody>
                {s.filters?.indentation && <tr><td className="l">Indentation Level = {s.filters.indentation}</td><td className="l warn-cell" style={{ whiteSpace: "normal" }}>Deeper accounts left out - see the report total below for how much</td></tr>}
                {s.filters?.income_balance && <tr><td className="l">Income/Balance = {s.filters.income_balance}</td><td className="l" style={{ whiteSpace: "normal" }}>Only {s.filters.income_balance.toLowerCase()} accounts; the other side of the books is missing</td></tr>}
                {s.filters?.net_change && <tr><td className="l">Net Change &lt;&gt; 0</td><td className="l" style={{ whiteSpace: "normal" }}>Accounts without movement missing</td></tr>}
                {s.filters?.accounts && <tr><td className="l">No. = {s.filters.accounts}</td><td className="l">Only these accounts</td></tr>}
                {(s.dropped ?? []).map((x: string) => <tr key={x}><td className="l">Column left out</td><td className="l">{x}</td></tr>)}
              </tbody></table>
              <div style={{ fontSize: 13 }}><b>Export again from Business Central:</b>
                <ol style={{ paddingLeft: 18, margin: "6px 0 0" }}>
                  <li>Open <b>Trial Balance by Period</b>; on the G/L Account filter tab clear <b>Income/Balance</b>, <b>Indentation Level</b> and any <b>Net Change</b> filter.</li>
                  <li>Starting date 1 July; periods up to the last month that is closed.</li>
                  <li>Send to Excel and upload; the file replaces these months.</li>
                </ol></div>
            </div>}

            {s.code === "CONTROL" && s.columns && <>
              <table><thead><tr><th className="l">Period column</th><th>Report total line</th><th>{s.compared_with} read</th><th>Not in the file</th></tr></thead>
                <tbody>{s.columns.map((c: any) => <tr key={c.key}><td className="l">{c.label}</td><td>{n0(c.report)}</td><td>{n0(c.read)}</td>
                  <td className={Math.abs(c.missing) >= 1 ? "warn-cell b" : ""}>{n0(c.missing)}</td></tr>)}</tbody></table>
              <p className="muted small-note">The report's own total line is compared with the accounts the file lists; the difference is what the export left out.</p></>}

            {s.code === "DRCR" && s.columns && <table><thead><tr><th className="l">Period column</th><th>Debits</th><th>Credits</th><th>Difference</th><th className="l">Possible cause</th></tr></thead>
              <tbody>{s.columns.map((c: any) => <tr key={c.key} className={Math.abs(c.difference) >= 1 ? "" : "muted"}>
                <td className="l">{c.label}</td><td>{n0(c.debits)}</td><td>{n0(c.credits)}</td>
                <td className={Math.abs(c.difference) >= 1 ? "warn-cell b" : ""}>{n0(c.difference)}</td>
                <td className="l" style={{ whiteSpace: "normal", fontSize: 12.5 }}>{c.hints.length ? c.hints.map((h: string, i: number) => <div key={i}>{h}</div>) : Math.abs(c.difference) >= 1 ? "No single row explains it - compare with the report's own total; rows may be missing from the export." : ""}</td></tr>)}</tbody></table>}

            {s.code === "BALANCE" && s.classes && <>
              <div className="grid g2">
                <table><thead><tr><th className="l">Class</th><th>Balance (debit +)</th></tr></thead>
                  <tbody>{s.classes.map((c: any) => <tr key={c.class}><td className="l">{c.class.toLowerCase()}</td><td>{n0(c.amount)}</td></tr>)}
                    <tr className="total"><td className="l">Should be zero</td><td>{n0(s.total)}</td></tr></tbody></table>
                <div style={{ fontSize: 13 }}>
                  <p style={{ marginTop: 0 }}><b>To resolve:</b></p>
                  <ol style={{ paddingLeft: 18, margin: 0 }}>
                    <li>Export the report again <b>without</b> the "Net Change &lt;&gt; 0" filter and upload it (it replaces these months).</li>
                    <li>Load last year's closing trial balance first, so unmoved accounts carry forward ({s.carried.length} carried now).</li>
                    <li>{s.anchored ? "The PSASB statements already start from the audited figures, so they balance regardless."
                      : <>Enter last year's audited figures: <button className="linkish" onClick={() => { onClose(); go("aud"); }}>Audited figures ›</button></>}</li>
                  </ol>
                </div>
              </div>
              {s.not_in_file.length > 0 && <details style={{ marginTop: 8 }}><summary style={{ cursor: "pointer", fontSize: 13 }}>{s.not_in_file.length} account(s) with a balance last year that are not in this file</summary>
                <table><thead><tr><th className="l">Account</th><th className="l">Name</th><th>Last year's closing</th></tr></thead>
                  <tbody>{s.not_in_file.map((r: any) => <tr key={r.account_no}><td className="l">{r.account_no}</td><td className="l">{r.name}</td><td>{n0(r.last_year)}</td></tr>)}</tbody></table></details>}
              {s.carried.length > 0 && <details style={{ marginTop: 8 }}><summary style={{ cursor: "pointer", fontSize: 13 }}>{s.carried.length} account(s) carried from last year's closing balance</summary>
                <table><thead><tr><th className="l">Account</th><th className="l">Name</th><th>Balance now</th></tr></thead>
                  <tbody>{s.carried.map((r: any) => <tr key={r.account_no}><td className="l">{r.account_no}</td><td className="l">{r.name}</td><td>{n0(r.balance)}</td></tr>)}</tbody></table></details>}
            </>}

            {s.code === "OPENING" && s.rows?.length > 0 && <>
              <table><thead><tr><th><input type="checkbox" checked={sel.size === s.rows.length} onChange={(e) => setSel(e.target.checked ? new Set(s.rows.map((r: any) => r.account_no)) : new Set())} /></th>
                <th className="l">Account</th><th className="l">Name</th><th>Opening in this file</th><th>Last year's closing</th><th>Difference</th></tr></thead>
                <tbody>{s.rows.map((r: any) => <tr key={r.account_no}>
                  <td><input type="checkbox" checked={sel.has(r.account_no)} onChange={(e) => { const n = new Set(sel); e.target.checked ? n.add(r.account_no) : n.delete(r.account_no); setSel(n); }} /></td>
                  <td className="l">{r.account_no}</td><td className="l">{r.name}</td><td>{n0(r.opening)}</td><td>{n0(r.last_year_closing)}</td><td className="warn-cell">{n0(r.difference)}</td></tr>)}</tbody></table>
              <div className="actions" style={{ marginTop: 8 }}>
                <button disabled={!sel.size} onClick={() => run(() => post(`/gl/uploads/${id}/opening`, { accounts: [...sel], by: user.get() }), `Opening set to last year's closing for ${sel.size} account(s)`).then(() => setSel(new Set()))}>
                  Use last year's closing for {sel.size || "the selected"} account(s)</button>
                <span className="muted small-note">Or load last year's trial balance again to bring in the late entries.</span>
              </div></>}

            {s.code === "NEW" && s.rows && <>
              <table><thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Class</th><th className="l">Budget line</th><th className="l">PSASB line</th></tr></thead>
                <tbody>{s.rows.map((r: any) => <tr key={r.account_no}><td className="l">{r.account_no}</td><td className="l">{r.name}</td><td className="l">{r.class}</td>
                  <td className={`l ${!r.budget_line && ["INCOME", "EXPENSE"].includes(r.class) ? "warn-cell" : ""}`}>{r.budget_line ?? "–"}</td>
                  <td className={`l ${!r.line_key ? "warn-cell" : ""}`} style={{ fontSize: 11.5 }}>{r.line_key ?? "not mapped"}</td></tr>)}</tbody></table>
              <button className="secondary" style={{ marginTop: 8 }} onClick={() => { onClose(); go("coa", { only: "unmapped" }); }}>Map them in Chart of accounts ›</button></>}

            {s.code === "ESTIMATED" && <button className="secondary" onClick={() => document.getElementById("gl-upload-btn")?.scrollIntoView({ behavior: "smooth" })}>Upload Trial Balance by Period</button>}
          </div>))}
      </div>
    </div>);
}

// ------------------------------------------------------------------ chart of accounts
function Accounts({ fy, onDone, initialOnly = "" }: { fy?: number; onDone: () => void; initialOnly?: string }) {
  const d = useApi<any>(`/gl/accounts?${qs({ fy })}`, [fy]);
  const notify = useNotify();
  const [f, setF] = useState({ q: "", only: initialOnly, cls: "" });
  const x = d.data;
  const tgroups = useMemo(() => {
    if (!x) return [];
    const stmt = x.targets.filter((t: any) => t.statement !== "NOTE");
    return stmt.map((s: any) => ({ s, notes: x.targets.filter((t: any) => t.parent_key === s.key) }));
  }, [x]);
  if (!x) return d.error ? <ErrorBox error={d.error} /> : <Loading />;
  const rows = x.accounts.filter((a: any) => a.kind === "POSTING")
    .filter((a: any) => !f.q || `${a.account_no} ${a.name} ${a.line_label ?? ""} ${a.note_line ?? ""}`.toLowerCase().includes(f.q.toLowerCase()))
    .filter((a: any) => !f.cls || a.class === f.cls)
    .filter((a: any) => f.only !== "unmapped" || !a.line_key || a.line_missing)
    .filter((a: any) => f.only !== "nobudget" || (!a.budget_line && ["INCOME", "EXPENSE"].includes(a.class)));
  const save = async (no: string, body: any) => {
    try { await put(`/gl/accounts/${no}`, { ...body, by: user.get() }); d.reload(); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const automap = async (all: boolean) => {
    if (all && !confirm("Re-suggest every mapping from the rules? Changes made by hand are replaced.")) return;
    const r: any = await post("/gl/accounts/automap", { fy, all, by: user.get() });
    notify({ tone: "success", title: `${r.psasb_lines} PSASB and ${r.budget_lines} budget mappings suggested`, text: `Budget monitoring updated: ${r.budget?.figures ?? 0} figures.` });
    d.reload(); onDone();
  };
  const importMap = () => {
    const inp = document.createElement("input");
    inp.type = "file"; inp.accept = ".xlsx";
    inp.onchange = async () => {
      const file = inp.files?.[0]; if (!file) return;
      const fd = new FormData(); fd.append("file", file); fd.append("by", user.get());
      try {
        const r: any = await post("/gl/accounts/import", fd);
        notify({ tone: r.unknown_keys.length ? "warning" : "success", title: `${r.accounts} account(s) read`,
          text: r.unknown_keys.length ? `Unknown PSASB line keys: ${r.unknown_keys.slice(0, 5).join("; ")}` : undefined });
        d.reload(); onDone();
      } catch (e: any) { notify({ tone: "error", title: "Import failed", text: e.message }); }
    };
    inp.click();
  };
  const unm = x.accounts.filter((a: any) => a.kind === "POSTING" && (!a.line_key || a.line_missing)).length;
  return (
    <>
      <div className="card filters"><div className="filter-row">
        <label className="f">Search<input style={{ width: 220, padding: "7px 9px" }} value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} placeholder="account, name, line" /></label>
        <label className="f">Class<select value={f.cls} onChange={(e) => setF({ ...f, cls: e.target.value })}>
          <option value="">All</option>{["INCOME", "EXPENSE", "ASSET", "LIABILITY", "EQUITY"].map((c) => <option key={c}>{c}</option>)}</select></label>
        <label className="f">Show<select value={f.only} onChange={(e) => setF({ ...f, only: e.target.value })}>
          <option value="">All accounts</option><option value="unmapped">Not mapped to a PSASB line ({unm})</option>
          <option value="nobudget">Income/expense without a budget line</option></select></label>
        <span className="spacer" />
        <button className="secondary" onClick={() => automap(false)}>Suggest missing</button>
        <button className="secondary" onClick={() => automap(true)}>Re-suggest all</button>
        <button className="secondary" onClick={() => download(`/gl/accounts/export?${qs({ fy })}`)}><Icon name="download" size={15} /> Mapping file</button>
        <button className="secondary" onClick={importMap}><Icon name="upload" size={15} /> Import mapping</button>
      </div></div>
      <p className="muted small-note">Template in force: {x.framework?.name}. Mapping to a note line also fills the statement line above it. A change to a budget line
        updates budget monitoring straight away.</p>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap" style={{ maxHeight: "70vh" }}><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Class</th><th>Movement FY {fyLabel(x.fy)}</th>
          <th>Balance</th><th className="l">Budget line</th><th className="l">PSASB line</th></tr></thead>
        <tbody>{rows.map((a: any) => (
          <tr key={a.account_no}>
            <td className="l">{a.account_no}</td><td className="l">{a.name}</td>
            <td className="l"><select value={a.class} style={{ width: 112 }} onChange={(e) => save(a.account_no, { class: e.target.value })} title={a.class_set ? "Set by hand" : "From the account number"}>
              {["INCOME", "EXPENSE", "ASSET", "LIABILITY", "EQUITY"].map((c) => <option key={c}>{c}</option>)}</select></td>
            <td>{n0(a.movement)}</td><td>{n0(a.balance)}</td>
            <td className="l"><select value={a.budget_line ?? ""} onChange={(e) => save(a.account_no, { budget_line: e.target.value || null })} style={{ width: 230 }}>
              <option value="">–</option>{x.budget_lines.map((b: any) => <option key={b.code} value={b.code}>{b.code} · {b.name}</option>)}</select></td>
            <td className={`l ${!a.line_key || a.line_missing ? "warn-cell" : ""}`}>
              <select value={a.line_key ?? ""} onChange={(e) => save(a.account_no, { line_key: e.target.value || null })} style={{ width: 330 }}>
                <option value="">– not mapped –</option>
                {a.line_missing && <option value={a.line_key}>{a.line_key} (not in this template)</option>}
                {tgroups.map(({ s, notes }: any) => (
                  <optgroup key={s.key} label={`${s.statement === "SOPL" ? "P&L" : "SOFP"} · ${s.label}`}>
                    <option value={s.key}>{s.label}</option>
                    {notes.map((n: any) => <option key={n.key} value={n.key}>  ↳ {n.label}</option>)}
                  </optgroup>))}
              </select>
              {a.note_line && <div className="muted" style={{ fontSize: 11 }}>{a.statement === "SOPL" ? "P&L" : "SOFP"} · {a.line_label}</div>}</td>
          </tr>))}</tbody>
      </table></div></div>
    </>);
}

// ------------------------------------------------------------------ reporting templates
function Templates({ onDone }: { onDone: () => void }) {
  const d = useApi<any[]>("/gl/frameworks", []);
  const notify = useNotify();
  const [sel, setSel] = useState<number | null>(null);
  const [form, setForm] = useState({ kind: "QUARTERLY", from_fy: new Date().getMonth() >= 6 ? new Date().getFullYear() : new Date().getFullYear() - 1, name: "" });
  const [busy, setBusy] = useState(false);
  const load = () => {
    const inp = document.createElement("input");
    inp.type = "file"; inp.accept = ".docx";
    inp.onchange = async () => {
      const file = inp.files?.[0]; if (!file) return;
      const fd = new FormData();
      fd.append("file", file); fd.append("kind", form.kind); fd.append("from_fy", String(form.from_fy));
      if (form.name) fd.append("name", form.name);
      fd.append("by", user.get());
      setBusy(true);
      try {
        const r: any = await post("/gl/frameworks", fd);
        notify({ tone: "success", title: `${file.name} read as a draft`, text: `${r.compare.new.length} new, ${r.compare.renamed.length} renamed, ${r.compare.removed.length} removed line(s). Review and activate.` });
        d.reload(); setSel(r.framework.id);
      } catch (e: any) { notify({ tone: "error", title: "Template not read", text: e.message }); }
      finally { setBusy(false); }
    };
    inp.click();
  };
  return (
    <>
      <div className="grid g2">
        <div className="card">
          <h3 style={{ marginTop: 0 }}>Load a new PSASB template</h3>
          <p className="muted" style={{ fontSize: 13 }}>Download the reporting template for water services providers from psasb.go.ke (Word),
            choose the year it applies from and upload it. It is read into a draft and compared with the template in force:
            lines that keep their meaning keep their mapped accounts; new and removed lines are listed for review.</p>
          <div className="form-grid">
            <label>Kind<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="QUARTERLY">Quarterly</option><option value="ANNUAL">Annual</option></select></label>
            <label>Applies from<select value={form.from_fy} onChange={(e) => setForm({ ...form, from_fy: Number(e.target.value) })}>
              {[0, 1, 2, 3].map((k) => { const y = new Date().getFullYear() - 1 + k; return <option key={y} value={y}>FY {fyLabel(y)}</option>; })}</select></label>
            <label style={{ gridColumn: "1 / -1" }}>Name (optional)<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          </div>
          <button onClick={load} disabled={busy} style={{ marginTop: 10 }}><Icon name="upload" size={15} /> {busy ? "Reading…" : "Upload template (.docx)"}</button>
        </div>
        <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
          <thead><tr><th className="l">Template</th><th className="l">Kind</th><th className="l">From</th><th className="l">Status</th><th>Lines</th><th /></tr></thead>
          <tbody>{(d.data ?? []).map((f) => <tr key={f.id} className={sel === f.id ? "selected" : ""}>
            <td className="l"><button className="linkish" onClick={() => setSel(f.id)}>{f.name}</button><div className="muted" style={{ fontSize: 11.5 }}>{f.code} · {f.source_file}</div></td>
            <td className="l">{f.kind.toLowerCase()}</td><td className="l">FY {fyLabel(f.from_fy)}</td>
            <td className="l"><span className={`badge ${f.status === "ACTIVE" ? "ok" : f.status === "DRAFT" ? "warn" : ""}`}>{f.status.toLowerCase()}</span></td>
            <td>{f.lines}</td><td><button className="ghost small" onClick={() => setSel(f.id)}>Open</button></td></tr>)}</tbody>
        </table></div></div>
      </div>
      {sel && <TemplateDetail fid={sel} onChange={() => { d.reload(); onDone(); }} onDeleted={() => { setSel(null); d.reload(); }} />}
    </>);
}

function TemplateDetail({ fid, onChange, onDeleted }: { fid: number; onChange: () => void; onDeleted: () => void }) {
  const f = useApi<any>(`/gl/frameworks/${fid}`, [fid]);
  const c = useApi<any>(`/gl/frameworks/${fid}/compare`, [fid]);
  const notify = useNotify();
  const [st, setSt] = useState("SOFP");
  const [add, setAdd] = useState<{ after: string; label: string } | null>(null);
  if (!f.data) return <Loading />;
  const fw = f.data;
  const activate = async () => {
    if (!confirm(`Use "${fw.name}" for statements from FY ${fyLabel(fw.from_fy)}? The template now in force for those years is retired.`)) return;
    await post(`/gl/frameworks/${fid}/activate`, { by: user.get() }); f.reload(); onChange();
  };
  const remove = async () => { if (confirm("Delete this draft?")) { await del(`/gl/frameworks/${fid}`); onDeleted(); } };
  const saveLine = async () => {
    if (!add) return;
    try { await post(`/gl/frameworks/${fid}/lines`, { label: add.label, after: add.after, statement: st === "NOTE" ? "NOTE" : st }); setAdd(null); f.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Line not added", text: e.message }); }
  };
  const lines = fw.lines.filter((l: any) => l.statement === st);
  const cmp = c.data;
  return (
    <div className="card">
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <h3 style={{ margin: 0, flex: 1 }}>{fw.name} <span className={`badge ${fw.status === "ACTIVE" ? "ok" : "warn"}`}>{fw.status.toLowerCase()}</span></h3>
        {fw.status !== "ACTIVE" && <button onClick={activate}><Icon name="check" size={15} /> Activate from FY {fyLabel(fw.from_fy)}</button>}
        {fw.status === "DRAFT" && <button className="secondary" onClick={remove}>Delete draft</button>}
      </div>
      {cmp?.based_on && (
        <div style={{ margin: "12px 0" }}>
          <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>Compared with {cmp.based_on.name}</div>
          <div className="grid g2">
            <Change title="New lines - map accounts to them if they apply" rows={cmp.new.map((l: any) => [l.statement, l.label, l.note_ref ?? ""])} />
            <Change title="Removed lines" tone="bad" rows={cmp.removed.map((l: any) => [l.statement, l.label, l.had_accounts ? "has mapped accounts - remap" : ""])} />
            <Change title="Reworded or moved (mapping kept)" rows={cmp.renamed.map((l: any) => [l.statement, `${l.old_label ?? ""} → ${l.label}`, l.change === "MOVED" ? "moved" : ""])} />
            <Change title="Note numbers changed" rows={cmp.renumbered.map((l: any) => [l.statement, l.label, `${l.old_note ?? "–"} → ${l.note_ref ?? "–"}`])} />
          </div>
        </div>)}
      <Tabs tabs={[["SOPL", "Profit or loss"], ["SOFP", "Financial position"], ["SOCF", "Cash flows"], ["BUDGET", "Budget vs actual"], ["SOCE", "Changes in equity"], ["NOTE", "Note lines"]]}
        value={st} onChange={setSt} />
      <div className="tbl-wrap" style={{ maxHeight: "55vh" }}><table>
        <thead><tr><th className="l">Line</th><th className="l">Key</th><th className="l">Note</th><th className="l">Kind</th><th>Accounts</th><th className="l">Change</th><th /></tr></thead>
        <tbody>{lines.map((l: any) => <Fragment key={l.key}>
          <tr className={l.kind === "HEADING" ? "section" : l.kind === "TOTAL" ? "total" : ""}>
            <td className="l" style={{ paddingLeft: l.statement === "NOTE" ? 22 : undefined }}>{l.statement === "NOTE" && <span className="muted">{fw.lines.find((p: any) => p.key === l.parent_key)?.label} › </span>}{l.label}</td>
            <td className="l muted" style={{ fontSize: 11 }}>{l.key}{fw.formulas[l.key] ? <div title={fw.formulas[l.key]}>= {fw.formulas[l.key].split(/[+-]/).length} lines</div> : null}</td>
            <td className="l">{l.note_ref ?? ""}</td><td className="l">{l.kind.toLowerCase()}</td><td>{l.accounts || ""}</td>
            <td className="l">{l.change && <span className={`badge ${l.change === "ENTITY" ? "note" : "warn"}`}>{l.change.toLowerCase()}</span>}</td>
            <td>{l.kind !== "HEADING" && <button className="ghost small" title="Add an entity line after this one" onClick={() => setAdd({ after: l.key, label: "" })}><Icon name="plus" size={13} /></button>}
              {l.change === "ENTITY" && <button className="ghost small" onClick={async () => { await del(`/gl/frameworks/${fid}/lines/${encodeURIComponent(l.key)}`); f.reload(); }}><Icon name="x" size={13} /></button>}</td>
          </tr>
          {add?.after === l.key && <tr><td colSpan={7} className="l">
            <input autoFocus value={add!.label} placeholder="Name of the new line (e.g. Capital grants and reserves)" style={{ width: 360 }}
              onChange={(e) => setAdd({ after: add!.after, label: e.target.value })} onKeyDown={(e) => e.key === "Enter" && saveLine()} />
            <button className="small" onClick={saveLine} style={{ marginLeft: 6 }}>Add</button>
            <button className="ghost small" onClick={() => setAdd(null)}>Cancel</button>
            <span className="muted small-note"> An entity line is included in the same total as the line above it.</span></td></tr>}
        </Fragment>)}</tbody>
      </table></div>
    </div>);
}

function Change({ title, rows, tone }: { title: string; rows: string[][]; tone?: string }) {
  const [all, setAll] = useState(false);
  return (
    <div className="card" style={{ margin: 0, padding: 10 }}>
      <b style={{ fontSize: 13 }}>{title} <span className={`badge ${tone ?? "note"}`}>{rows.length}</span></b>
      <div style={{ fontSize: 12.5, marginTop: 6 }}>
        {(all ? rows : rows.slice(0, 6)).map((r, i) => <div key={i}><span className="muted">{r[0]}</span> {r[1]} {r[2] && <span className="muted">· {r[2]}</span>}</div>)}
        {rows.length > 6 && <button className="linkish" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}
      </div>
    </div>);
}

// ------------------------------------------------------------------ audited figures
function Audited({ m }: { m: Meta }) {
  const [fy, setFy] = useState<number>((m.fys[0]?.fy ?? m.default_fy) - 1);
  const d = useApi<any>(`/gl/audited?fy=${fy}`, [fy]);
  const notify = useNotify();
  const [vals, setVals] = useState<Record<string, string>>({});
  useEffect(() => { setVals({}); }, [fy]);
  const years = [...new Set([...m.fys.map((x) => x.fy - 1), ...m.fys.map((x) => x.fy)])].sort();
  const save = async () => {
    const values: Record<string, number | null> = {};
    Object.entries(vals).forEach(([k, v]) => { values[k] = v.trim() === "" ? null : Number(v.replace(/,/g, "")); });
    await put("/gl/audited", { fy, values, source: "Entered", by: user.get() });
    notify({ tone: "success", title: `Audited figures for FY ${fyLabel(fy)} saved` });
    setVals({}); d.reload();
  };
  return (
    <>
      <div className="card info">The audited statement of financial position at 30 June is the starting point for the next year's balance sheet
        (each line moves with the ledger from there), and the audited figures are the comparatives. Enter them once the audit is signed;
        FY 2024/25 and FY 2025/26 were taken from the reviewed FY 2025/26 financial statements.</div>
      <div className="card filters"><div className="filter-row">
        <label className="f">Audited year<select value={fy} onChange={(e) => setFy(Number(e.target.value))}>
          {years.map((y) => <option key={y} value={y}>FY {fyLabel(y)} (30 June {y + 1})</option>)}</select></label>
        <span className="spacer" />
        <button onClick={save} disabled={!Object.keys(vals).length}>Save</button>
      </div></div>
      {!d.data ? <Loading /> : (
        <div className="grid g2">{["SOFP", "SOPL"].map((st) => (
          <div key={st} className="card" style={{ padding: 0 }}>
            <div className="drill-bar"><b>{st === "SOFP" ? "Financial position at 30 June " + (fy + 1) : "Profit or loss for the year"}</b></div>
            <table className="stmt"><tbody>{d.data.lines.filter((l: any) => l.statement === st).map((l: any) =>
              l.kind === "LINE" ? <tr key={l.key}><td className="l">{l.label}</td>
                <td><input style={{ width: 150, textAlign: "right" }} value={vals[l.key] ?? (l.value === null ? "" : n0(l.value))}
                  onChange={(e) => setVals({ ...vals, [l.key]: e.target.value })} /></td></tr>
                : <tr key={l.key} className={l.kind === "HEADING" ? "section" : "total"}><td className="l" colSpan={2}>{l.label}</td></tr>)}</tbody></table>
          </div>))}</div>)}
    </>);
}

// ------------------------------------------------------------------ journals
function Journals({ m, fy }: { m: Meta; fy?: number }) {
  const y = fy ?? m.default_fy;
  const d = useApi<any[]>(`/gl/journals?fy=${y}`, [y]);
  const accts = useApi<any>(`/gl/accounts?fy=${y}`, [y]);
  const notify = useNotify();
  const blank = () => ({ fy: y, month: m.fys.find((x) => x.fy === y)?.last_month ?? 11, reference: "", description: "", kind: "ADJUSTMENT",
    lines: [{ account_no: "", debit: "", credit: "", memo: "" }, { account_no: "", debit: "", credit: "", memo: "" }] });
  const [j, setJ] = useState<any>(null);
  const names = useMemo(() => Object.fromEntries((accts.data?.accounts ?? []).map((a: any) => [a.account_no, a.name])), [accts.data]);
  const dr = j ? j.lines.reduce((a: number, l: any) => a + (Number(l.debit) || 0), 0) : 0;
  const cr = j ? j.lines.reduce((a: number, l: any) => a + (Number(l.credit) || 0), 0) : 0;
  const save = async () => {
    try {
      if (j.id) await put(`/gl/journals/${j.id}`, { ...j, by: user.get() }); else await post("/gl/journals", { ...j, by: user.get() });
      setJ(null); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Journal not saved", text: e.message }); }
  };
  const act = async (id: number, what: "post" | "delete") => {
    if (what === "post" && !confirm("Post this journal? It then counts in the statements and budget monitoring and can only be reversed by another journal.")) return;
    if (what === "post") await post(`/gl/journals/${id}/post`, { by: user.get() }); else await del(`/gl/journals/${id}`);
    d.reload();
  };
  return (
    <>
      <div className="card info">Use adjusting journals for year-end and audit adjustments that are not in the ERP (accruals, depreciation true-up,
        reclassifying the current portion of a loan, bad-debt provision). Draft journals do not count; posted ones count in the statements,
        the linking TB and budget monitoring. Post the same entries in the ERP so the next trial balance agrees.</div>
      {!j && <button onClick={() => setJ(blank())}><Icon name="plus" size={15} /> New journal</button>}
      {j && (
        <div className="card">
          <div className="form-grid">
            <label>Month<select value={j.month} onChange={(e) => setJ({ ...j, month: Number(e.target.value) })}>
              {MONTHS.map((x, i) => <option key={x} value={i}>{monthDate(y, i)}</option>)}</select></label>
            <label>Reference<input value={j.reference ?? ""} onChange={(e) => setJ({ ...j, reference: e.target.value })} /></label>
            <label>Type<select value={j.kind} onChange={(e) => setJ({ ...j, kind: e.target.value })}>
              {["ADJUSTMENT", "AUDIT", "RECLASSIFICATION", "ACCRUAL", "OPENING"].map((k) => <option key={k}>{k}</option>)}</select></label>
            <label style={{ gridColumn: "1 / -1" }}>Description<input value={j.description} onChange={(e) => setJ({ ...j, description: e.target.value })} /></label>
          </div>
          <datalist id="gl-accts">{(accts.data?.accounts ?? []).filter((a: any) => a.kind === "POSTING").map((a: any) => <option key={a.account_no} value={a.account_no}>{a.name}</option>)}</datalist>
          <table style={{ marginTop: 10 }}><thead><tr><th className="l">Account</th><th className="l">Name</th><th>Debit</th><th>Credit</th><th className="l">Memo</th><th /></tr></thead>
            <tbody>{j.lines.map((l: any, i: number) => {
              const upd = (k: string, v: string) => setJ({ ...j, lines: j.lines.map((x: any, k2: number) => (k2 === i ? { ...x, [k]: v } : x)) });
              return <tr key={i}>
                <td className="l"><input list="gl-accts" value={l.account_no} onChange={(e) => upd("account_no", e.target.value)} style={{ width: 110 }} /></td>
                <td className="l muted">{names[l.account_no] ?? ""}</td>
                <td><input value={l.debit} onChange={(e) => upd("debit", e.target.value)} style={{ width: 120, textAlign: "right" }} /></td>
                <td><input value={l.credit} onChange={(e) => upd("credit", e.target.value)} style={{ width: 120, textAlign: "right" }} /></td>
                <td className="l"><input value={l.memo ?? ""} onChange={(e) => upd("memo", e.target.value)} /></td>
                <td><button className="ghost small" onClick={() => setJ({ ...j, lines: j.lines.filter((_: any, k2: number) => k2 !== i) })}><Icon name="x" size={13} /></button></td></tr>;
            })}
              <tr className="total"><td className="l" colSpan={2}><button className="ghost small" onClick={() => setJ({ ...j, lines: [...j.lines, { account_no: "", debit: "", credit: "", memo: "" }] })}>
                <Icon name="plus" size={13} /> Line</button></td><td>{n0(dr)}</td><td>{n0(cr)}</td>
                <td className={`l ${Math.abs(dr - cr) > 0.005 ? "warn-cell" : ""}`}>{Math.abs(dr - cr) > 0.005 ? `Out of balance by ${n0(dr - cr)}` : "Balanced"}</td><td /></tr></tbody></table>
          <div className="actions" style={{ marginTop: 10 }}><button onClick={save}>Save draft</button><button className="secondary" onClick={() => setJ(null)}>Cancel</button></div>
        </div>)}
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Month</th><th className="l">Reference</th><th className="l">Description</th><th className="l">Type</th><th>Amount</th><th className="l">Status</th><th /></tr></thead>
        <tbody>{(d.data ?? []).length === 0 && <tr><td colSpan={7} className="l muted">No journals for FY {fyLabel(y)}.</td></tr>}
          {(d.data ?? []).map((x) => <tr key={x.id}>
            <td className="l">{monthDate(x.fy, x.month)}</td><td className="l">{x.reference}</td>
            <td className="l">{x.description}<div className="muted" style={{ fontSize: 11.5 }}>{x.lines.map((l: any) => `${l.account_no} ${Number(l.debit) ? "Dr " + n0(l.debit) : "Cr " + n0(l.credit)}`).join(" · ")}</div></td>
            <td className="l">{x.kind.toLowerCase()}</td><td>{n0(x.lines.reduce((a: number, l: any) => a + Number(l.debit), 0))}</td>
            <td className="l"><span className={`badge ${x.status === "POSTED" ? "ok" : "warn"}`}>{x.status.toLowerCase()}</span></td>
            <td>{x.status === "DRAFT" && <>
              <button className="ghost small" onClick={() => setJ({ ...x, lines: x.lines.map((l: any) => ({ ...l, debit: Number(l.debit) || "", credit: Number(l.credit) || "" })) })}>Edit</button>
              <button className="ghost small" onClick={() => act(x.id, "post")}>Post</button>
              <button className="ghost small" onClick={() => act(x.id, "delete")}>Delete</button></>}</td></tr>)}</tbody>
      </table></div></div>
    </>);
}



// ------------------------------------------------------------------ revenue: billing system vs ledger
const ST: Record<string, { cls: string; label: string }> = {
  matched: { cls: "ok", label: "matched" }, minor: { cls: "note", label: "minor" }, timing: { cls: "note", label: "timing" },
  variance: { cls: "bad", label: "variance" }, "no TB": { cls: "warn", label: "no TB" }, "no billing": { cls: "warn", label: "no billing" },
};

function RevenueRecon({ m, fy, setFy }: { m: Meta; fy?: number; setFy: (y: number) => void }) {
  const y = fy ?? m.default_fy;
  const d = useApi<any>(`/gl/revenue?fy=${y}`, [y]);
  const notify = useNotify();
  const [view, setView] = useState("variance");
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [cell, setCell] = useState<{ g: any; c: any } | null>(null);
  const x = d.data;
  const years = [...new Set([...m.fys.map((f) => f.fy), m.default_fy])].sort();
  const setSource = async (g: any, source: string) => {
    const note = source === "BILLING" ? prompt(`Why should budget monitoring use the billing-system figures for ${g.label}?`, g.source_note ?? "") : null;
    if (source === "BILLING" && note === null) return;
    try {
      const r: any = await put("/gl/revenue/source", { fy: y, group: g.key, source, note, by: user.get() });
      notify({ tone: "success", title: `${g.label}: budget monitoring now uses the ${source === "GL" ? "general ledger" : "billing system"}`, text: `${r.figures ?? 0} figures updated.` });
      d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const months = x ? x.month_labels.map((lab: string, i: number) => ({ lab, i })).filter(({ i }: any) => x.totals[i].billing !== null || x.totals[i].gl !== null) : [];
  const rows = x ? x.rows.filter((g: any) => (g.billing || g.gl) && (!onlyOpen || g.open)) : [];
  const tv = x ? x.totals.reduce((a: number, t: any) => a + (t.variance ?? 0), 0) : 0;
  const open = x ? x.rows.reduce((a: number, g: any) => a + g.open, 0) : 0;
  return (
    <>
      <div className="card info">Billing figures are the sales report (invoices by bill type) and the account adjustments uploaded under Data;
        ledger figures are the income accounts of the trial balance. Variance = ledger − billing. Click a month for what makes up both sides,
        the likely cause and a note. <b>Source</b> chooses which figures budget monitoring uses for that group this year: the ledger (the
        books of account, default) or the billing system (e.g. while a month's postings are being corrected).</div>
      <div className="card filters"><div className="filter-row">
        <label className="f">Financial year<select value={y} onChange={(e) => setFy(Number(e.target.value))}>
          {years.map((v) => <option key={v} value={v}>FY {fyLabel(v)}</option>)}</select></label>
        <label className="f">Show<select value={view} onChange={(e) => setView(e.target.value)}>
          <option value="variance">Variance (ledger − billing)</option><option value="billing">Billing system</option><option value="gl">General ledger</option></select></label>
        <label className="muted small-note" style={{ alignSelf: "end", display: "flex", gap: 6 }}><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} /> only groups with open variances</label>
        <span className="spacer" />
        <button onClick={() => download(`/gl/revenue/export?fy=${y}`)}><Icon name="download" size={15} /> Export Excel</button>
      </div></div>
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Billed (sales + adjustments)" value={compact(x.totals.reduce((a: number, t: any) => a + (t.gl !== null ? t.billing ?? 0 : 0), 0))} hint="months with a trial balance" />
            <Stat label="Posted in the ledger" value={compact(x.totals.reduce((a: number, t: any) => a + (t.billing !== null ? t.gl ?? 0 : 0), 0))} />
            <Stat label="Variance" value={n0(tv)} tone={Math.abs(tv) > 1 ? "warn" : "ok"} />
            <Stat label="Variances to explain" value={String(open)} tone={open ? "warn" : "ok"} hint={`TB months: ${Object.keys(x.gl_months).join(", ") || "none"} · sales: ${x.sales_months.join(", ") || "none"}`} />
          </div>
          <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
            <thead><tr><th className="l">Revenue group</th>{months.map(({ lab }: any) => <th key={lab}>{lab}</th>)}<th>Billing</th><th>Ledger</th><th>Variance</th><th className="l">Source for budget</th></tr></thead>
            <tbody>
              {rows.map((g: any) => (
                <tr key={g.key}>
                  <td className="l" title={`Bill types: ${g.bill_types.join(", ")}\nAccounts: ${g.accounts.map((a: any) => a.no + " " + (a.name ?? "")).join(", ")}`}>{g.label}</td>
                  {months.map(({ i }: any) => {
                    const c = g.months[i];
                    const v = view === "variance" ? c.variance : view === "billing" ? c.billing : c.gl;
                    const st = ST[c.status];
                    return <td key={i} className={c.status === "variance" && view === "variance" ? "warn-cell" : ""}>
                      {c.status === "no data" ? "" : <button className="fig" onClick={() => setCell({ g, c })} title={`${c.status}${c.cause ? " - " + c.cause : ""}${c.note ? "\nNote: " + c.note : ""}`}>
                        {view === "variance" && c.status === "matched" ? "✓" : view === "variance" && (c.status === "no TB" || c.status === "no billing") ? st.label : n0(v)}
                      </button>}{c.note && <span title={c.note} style={{ color: "#1f5fae" }}> •</span>}</td>;
                  })}
                  <td>{n0(g.billing)}</td><td>{n0(g.gl)}</td><td className={Math.abs(g.variance) > 1 ? "b warn-cell" : ""}>{n0(g.variance)}</td>
                  <td className="l"><select value={g.source} onChange={(e) => setSource(g, e.target.value)} title={g.source_note ?? ""}>
                    <option value="GL">Ledger</option><option value="BILLING">Billing system</option></select></td>
                </tr>))}
              <tr className="total"><td className="l">Total</td>{months.map(({ i }: any) => {
                const t = x.totals[i]; const v = view === "variance" ? t.variance : view === "billing" ? t.billing : t.gl;
                return <td key={i}>{v === null ? "" : view === "variance" && Math.abs(v) <= 1 ? "✓" : n0(v)}</td>; })}
                <td>{n0(x.rows.reduce((a: number, g: any) => a + g.billing, 0))}</td><td>{n0(x.rows.reduce((a: number, g: any) => a + g.gl, 0))}</td><td>{n0(tv)}</td><td /></tr>
            </tbody></table></div></div>
          <div className="grid g2">
            <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Billed but not income</b></div>
              <table><tbody>{x.unmapped_bill_types.length === 0 ? <tr><td className="l muted">None</td></tr> : x.unmapped_bill_types.map((b: any) => <tr key={b.bill_type}>
                <td className="l">{b.bill_type}<div className="muted" style={{ fontSize: 11.5 }}>{b.note ?? "No income account paired - tell the administrator"}</div></td><td>{n0(b.amount)}</td></tr>)}</tbody></table></div>
            <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Income in the ledger not billed through the billing system</b></div>
              <table><tbody>{x.other_income.length === 0 ? <tr><td className="l muted">None</td></tr> : x.other_income.map((b: any) => <tr key={b.account_no}>
                <td className="l">{b.account_no} {b.name}</td><td>{n0(b.amount)}</td></tr>)}</tbody></table></div>
          </div>
        </>)}
      {cell && <RevenueCell fy={y} g={cell.g} c={cell.c} label={`${x.month_labels[cell.c.month]} ${new Date(x.months[cell.c.month]).getFullYear()}`}
        onClose={() => setCell(null)} onSaved={() => d.reload()} />}
    </>);
}

function RevenueCell({ fy, g, c, label, onClose, onSaved }: { fy: number; g: any; c: any; label: string; onClose: () => void; onSaved: () => void }) {
  const d = useApi<any>(`/gl/revenue/detail?${qs({ fy, group: g.key, month: c.month })}`, [g.key, c.month]);
  const [note, setNote] = useState(c.note ?? "");
  const notify = useNotify();
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  const save = async () => {
    await put("/gl/revenue/note", { fy, group: g.key, month: c.month, note, by: user.get() });
    notify({ tone: "success", title: "Note saved" }); onSaved(); onClose();
  };
  const x = d.data;
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide drill" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1 }}><div className="crumbs"><b>{g.label} · {label}</b></div>
            <h2 style={{ margin: "4px 0 0" }}>Variance {n0(c.variance)} <span className={`badge ${ST[c.status]?.cls ?? ""}`} style={{ fontSize: 12 }}>{c.status}</span></h2></div>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        {c.cause && <div className="card info" style={{ margin: "8px 0" }}>Likely cause: {c.cause}</div>}
        {!x ? <Loading /> : (
          <div className="grid g2">
            <div>
              <b>Billing system: {n0(c.billing)}</b>
              <table style={{ marginTop: 6 }}><thead><tr><th className="l">{g.key === "ADJ" ? "Type" : "Zone"}</th><th>Count</th><th>Amount</th></tr></thead>
                <tbody>{x.billing_by.map((r: any) => <tr key={r.k}><td className="l">{r.k}</td><td>{n0(r.n)}</td><td>{n0(r.amount)}</td></tr>)}</tbody></table>
            </div>
            <div>
              <b>General ledger: {n0(c.gl)}</b>{x.gl_state === "estimated" && <span className="badge warn" style={{ marginLeft: 6 }}>estimated month</span>}
              <table style={{ marginTop: 6 }}><thead><tr><th className="l">Account</th><th className="l">Name</th><th>Amount (credit +)</th></tr></thead>
                <tbody>{x.gl.map((r: any) => <tr key={r.account_no}><td className="l">{r.account_no}</td><td className="l">{r.name}</td><td>{n0(r.amount)}</td></tr>)}</tbody></table>
            </div>
          </div>)}
        {x && <>
          <b style={{ display: "block", marginTop: 12 }}>Largest {g.key === "ADJ" ? "adjustments" : "invoices"} ({x.items.length}{x.items.length === 300 ? "+" : ""})</b>
          <div className="tbl-wrap" style={{ maxHeight: 260 }}><table>
            <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Date</th><th className="l">{g.key === "ADJ" ? "Type" : "Bill type"}</th><th>Amount</th><th className="l">{g.key === "ADJ" ? "Particulars" : "Invoice"}</th></tr></thead>
            <tbody>{x.items.map((r: any, i: number) => <tr key={i}><td className="l">{r.acc_no}</td><td className="l">{r.name}</td><td className="l">{r.d ?? ""}</td>
              <td className="l">{r.t}</td><td>{n0(r.amount)}</td><td className="l" style={{ whiteSpace: "normal", fontSize: 12 }}>{r.particulars}</td></tr>)}</tbody></table></div></>}
        <div style={{ marginTop: 12 }}>
          <b>Note on this variance</b>
          <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <input style={{ flex: 1 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. posted in the ERP on 3 Nov; corrected by JV 2026/114" />
            <button onClick={save}>Save note</button>
          </div>
        </div>
      </div>
    </div>);
}
