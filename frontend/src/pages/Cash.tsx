/** v4.22: cash and bank — accounts, statements, the matching workbench and exceptions, reconciliations, transfers, petty cash,
 * imprests and the 13-week cash-flow forecast. MyImprests: a member of staff's own imprests. */
import { ReactNode, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { del, openTab, post, put } from "../api";
import { useAuth } from "../auth";
import { RecordDocuments } from "../components/Documents";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";

const today = () => new Date().toISOString().slice(0, 10);
const KIND_ICON: Record<string, string> = { BANK: "wallet", MPESA_PAYBILL: "receipt", MPESA_TILL: "receipt", MPESA_B2C: "send", PETTY_CASH: "layers" };
const STATUS_TONE: Record<string, string> = { APPROVED: "ok", DONE: "ok", PAID: "ok", CLOSED: "ok", MATCHED: "ok", SUBMITTED: "warn", REQUESTED: "warn",
  ISSUED: "info", SURRENDER_SUBMITTED: "warn", REJECTED: "bad", CANCELLED: "", UNMATCHED: "warn", IGNORED: "" };
const Badge = ({ s }: { s: string }) => <span className={`badge ${STATUS_TONE[s] ?? ""}`}>{s.toLowerCase().replace(/_/g, " ")}</span>;
const Amt = ({ v }: { v: any }) => <span className={Number(v) < 0 ? "neg" : ""} style={{ fontVariantNumeric: "tabular-nums" }}>{n2(v)}</span>;

function Modal({ title, sub, onClose, children, wide }: { title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  return <div className="modal-back" onClick={onClose}><div className={`modal ${wide ? "wide" : ""}`} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
    <div className="modal-head"><div style={{ flex: 1 }}><h2 style={{ margin: 0 }}>{title}</h2>{sub && <div className="small-note">{sub}</div>}</div>
      <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button></div>
    <div style={{ marginTop: 10 }}>{children}</div></div></div>;
}

function useAct() {
  const notify = useNotify();
  return async (fn: () => Promise<any>, ok?: string | ((r: any) => string), after?: (r: any) => void) => {
    try {
      const r = await fn();
      if (ok) notify({ tone: r?.warning ? "warning" : "success", title: "Done", text: r?.warning ?? (typeof ok === "function" ? ok(r) : ok) });
      after?.(r);
      return r;
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); return null; }
  };
}

export default function Cash() {
  const [sp, setSp] = useSearchParams();
  const acc = sp.get("account");
  const tab = acc ? "account" : sp.get("tab") ?? "overview";
  const go = (t: string, extra: Record<string, string> = {}) => setSp({ tab: t, ...extra });
  return <>
    <PageHeader title="Cash & bank" sub="Every shilling in the bank, on M-Pesa and in the cash boxes: statements in, matched to the cash book, reconciled and signed off by a second person. Transfers, petty cash and imprests follow the two-person rule; the forecast looks thirteen weeks ahead." />
    <Tabs tabs={[["overview", "Accounts"], ...(acc ? [["account", "Account"]] as [string, string][] : []), ["recons", "Reconciliations"], ["transfers", "Transfers"],
      ["petty", "Petty cash"], ["imprests", "Imprests"], ["suspense", "Suspense"], ["forecast", "13-week forecast"], ["setup", "Set-up"]]}
      value={tab} onChange={(t) => (t === "account" ? null : go(t))} />
    {tab === "overview" && <Overview open={(id) => setSp({ account: String(id) })} go={go} />}
    {tab === "account" && acc && <AccountView aid={Number(acc)} />}
    {tab === "recons" && <Recons focus={sp.get("r")} />}
    {tab === "transfers" && <Transfers />}
    {tab === "petty" && <Petty focus={sp.get("v")} />}
    {tab === "imprests" && <Imprests focus={sp.get("i")} />}
    {tab === "suspense" && <Suspense />}
    {tab === "forecast" && <Forecast />}
    {tab === "setup" && <Setup />}
  </>;
}

// ------------------------------------------------------------------ overview
function Overview({ open, go }: { open: (id: number) => void; go: (t: string) => void }) {
  const d = useApi<any>("/cash");
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const o = d.data;
  const w = o.waiting;
  return <>
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Cash held (cash book)" value={`KES ${n0(o.total)}`} hint={`${o.accounts.length} accounts`} />
      <Stat label="To match" value={n0(o.open_lines)} hint={`statement lines · ${n0(o.open_entries)} cash book entries open`} tone={o.open_lines ? "warn" : "ok"} />
      <Stat label="Suspense (unidentified)" value={`KES ${n0(o.suspense.s)}`} hint={`${o.suspense.n} items`} tone={Number(o.suspense.n) ? "warn" : "ok"} onClick={() => go("suspense")} />
      <Stat label="Waiting for a decision" value={n0(w.recons + w.transfers + w.petty + w.imprests)}
        hint={`${w.recons} reconciliations · ${w.transfers} transfers · ${w.petty} vouchers · ${w.imprests} imprests${w.to_issue ? ` · ${w.to_issue} to pay out` : ""}`} />
    </div>
    {(o.unreconciled.length > 0 || o.imprests_overdue.length > 0) && <div className="card warn" style={{ marginBottom: 12 }}>
      {o.unreconciled.length > 0 && <div><b>Not reconciled in the last 35 days:</b> {o.unreconciled.join(", ")}</div>}
      {o.imprests_overdue.length > 0 && <div><b>{o.imprests_overdue.length} imprest(s) overdue:</b> {o.imprests_overdue.slice(0, 6).map((i: any) => `${i.imprest_no} (${i.holder}, ${i.days} days)`).join(", ")}
        <button className="ghost small" onClick={() => go("imprests")}>Open</button></div>}
    </div>}
    {o.accounts.length === 0 && <div className="card info">No cash accounts yet. Add the bank accounts, M-Pesa paybills and petty cash boxes under <a onClick={() => go("setup")}>Set-up</a>, each with its ledger account.</div>}
    <div className="conn-grid">{o.accounts.map((a: any) => {
      const tone = a.low ? "bad" : a.open_lines ? "warn" : "ok";
      return <div key={a.id} className={`card conn ${tone} click`} onClick={() => open(a.id)}>
        <div className="conn-head"><Icon name={KIND_ICON[a.kind] ?? "wallet"} /><b>{a.code}</b><span className="small-note" style={{ marginLeft: "auto" }}>{a.kind_label}</span></div>
        <div className="small-note">{a.name}{a.bank ? ` · ${a.bank}` : ""}{a.account_no ? ` · ${a.account_no}` : ""}</div>
        <div style={{ fontSize: 20, fontWeight: 700, margin: "6px 0" }}>{n2(a.book_balance)}</div>
        <div className="small-note">{a.kind === "PETTY_CASH" ? `float ${n0(a.float_limit)} · custodian ${a.custodian}`
          : <>statement {n2(a.statement_balance)}{a.statement_gap ? <span className="badge bad" title="The bank's own balance differs from the lines imported">gap {n2(a.statement_gap)}</span> : null}
            {a.last_statement ? ` · to ${a.last_statement}` : " · no statement yet"}</>}</div>
        <div className="filter-row" style={{ gap: 6, marginTop: 4 }}>
          {a.open_lines > 0 && <span className="badge warn">{a.open_lines} to match</span>}
          {a.receipts_channel && <span className="badge info">{a.receipts_channel === "MPESA" ? "M-Pesa" : "bank"} receipts</span>}
          {a.connector && <span className="badge note">API</span>}
          {a.low && <span className="badge bad">below {n0(a.low_balance)}</span>}
          {a.last_recon ? <span className={`badge ${a.last_recon.status === "APPROVED" ? "ok" : "warn"}`}>reconciled {a.last_recon.as_at}{a.last_recon.status !== "APPROVED" ? " (waiting)" : ""}</span>
            : a.kind !== "PETTY_CASH" && <span className="badge">never reconciled</span>}
        </div>
      </div>;
    })}</div>
  </>;
}

// ------------------------------------------------------------------ one account: statements, workbench, exceptions, book
function AccountView({ aid }: { aid: number }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/cash/accounts/${aid}`);
  const [sub, setSub] = useState("work");
  const [n, setN] = useState(0);
  const reload = () => { d.reload(); setN(n + 1); };
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const { account: a, statement: sb, stats } = d.data;
  const petty = a.kind === "PETTY_CASH";
  const upload = async (f: File | undefined) => {
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    await act(() => post(`/cash/accounts/${aid}/statements`, fd),
      (r) => `${r.format}: ${r.new_lines} new line(s), ${r.duplicates} already held, ${r.matched ?? 0} matched automatically.${r.warnings?.length ? " ⚠ " + r.warnings.join(" · ") : ""}`, reload);
  };
  return <>
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="filter-row" style={{ alignItems: "baseline" }}>
        <h2 style={{ margin: 0 }}><Icon name={KIND_ICON[a.kind] ?? "wallet"} /> {a.code} <span className="muted" style={{ fontWeight: 400 }}>{a.name}</span></h2>
        <span className="small-note">{a.bank} {a.account_no} · ledger {a.gl_account_no}{d.data.locked_until ? ` · signed off to ${d.data.locked_until}` : ""}</span>
      </div>
      <div className="grid g4" style={{ marginTop: 10 }}>
        <Stat label="Cash book" value={n2(d.data.book_balance)} tone={Number(d.data.gl.difference) ? "warn" : undefined}
          hint={Number(d.data.gl.difference) ? `ledger moved ${n2(d.data.gl.gl_movement)}, cash book ${n2(d.data.gl.book_movement)}: check for journals straight to ${a.gl_account_no}` : `agrees with ledger ${a.gl_account_no}`} />
        {!petty && <Stat label="Statement" value={n2(sb.balance)} hint={sb.bank_reported != null ? `bank says ${n2(sb.bank_reported)}${sb.gap ? " — a statement may be missing" : ""}` : `lines to ${sb.last_line ?? "—"}`} tone={sb.gap ? "bad" : undefined} />}
        {!petty && <Stat label="Matched" value={`${n0(stats.matched)} / ${n0(stats.total)}`} hint={`${stats.auto_rate}% automatically · ${n0(stats.open)} open`} tone={stats.open ? "warn" : "ok"} />}
        {petty && <Stat label="Float" value={n2(a.float_limit)} hint={`up to ${n2(a.expense_limit)} a voucher`} />}
        <Stat label="Last reconciliation" value={d.data.recons[0]?.as_at ?? "never"} hint={d.data.recons[0] ? d.data.recons[0].status.toLowerCase() : ""} />
      </div>
      {can("cash", "add") && !petty && <div className="filter-row" style={{ marginTop: 10 }}>
        <label className="button secondary small"><Icon name="upload" /> Import statement (MT940, camt.053, CSV, Excel)
          <input type="file" hidden accept=".sta,.mt940,.txt,.xml,.csv,.xlsx,.xls" onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} /></label>
        {a.connector && <button className="secondary small" onClick={() => act(() => post(`/cash/accounts/${aid}/pull`, {}), (r) => r.error ? `Bank: ${r.error}` : r.skipped ?? `${r.new_lines ?? 0} new line(s) from the bank`, reload)}>Pull from the bank</button>}
        {a.receipts_channel && <button className="secondary small" onClick={() => act(() => post(`/cash/accounts/${aid}/sync`, {}), (r) => `${r.added} receipt(s) added, ${r.dropped} reversed`, reload)}>Read customer receipts</button>}
        <button className="secondary small" onClick={() => act(() => post(`/cash/accounts/${aid}/automatch`, {}), (r) => `${r.matched} matched, ${r.open} still open`, reload)}>Match automatically</button>
        <span className="small-note">Samples: {["mt940", "camt", "csv"].map((f) => <a key={f} style={{ marginRight: 6 }} onClick={() => openTab(`/cash/template?format=${f}`)}>{f}</a>)}</span>
      </div>}
    </div>
    <Tabs tabs={petty ? [["book", "Cash book"], ["count", "Cash counts"], ["docs", "Documents"]]
      : [["work", "Matching workbench"], ["exceptions", "Exceptions"], ["lines", "Statement lines"], ["book", "Cash book"], ["statements", "Statements imported"], ["docs", "Documents"]]}
      value={petty && sub === "work" ? "book" : sub} onChange={setSub} />
    {sub === "work" && !petty && <Workbench aid={aid} key={`w${n}`} onChange={reload} />}
    {sub === "exceptions" && <Exceptions aid={aid} acc={a} key={`e${n}`} onChange={reload} />}
    {sub === "lines" && <Lines aid={aid} key={`l${n}`} onChange={reload} />}
    {(sub === "book" || (petty && sub === "work")) && <Book aid={aid} key={`b${n}`} onChange={reload} />}
    {sub === "statements" && <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Imported</th><th className="l">Format</th><th className="l">Period</th>
      <th>Opening</th><th>Closing</th><th>Lines</th><th>New</th><th>Already held</th><th className="l">Checks</th></tr></thead><tbody>
      {d.data.statements.map((s: any) => <tr key={s.id}><td className="l">{dateTime(s.imported_at)}<div className="small-note">{s.file_name ?? "from the bank's API"} · {s.imported_by}</div></td>
        <td className="l">{s.format}</td><td className="l">{s.period_from} – {s.period_to}</td><td>{n2(s.opening)}</td><td>{n2(s.closing)}</td><td>{s.lines}</td><td>{s.new_lines}</td><td>{s.duplicates}</td>
        <td className="l small-note">{(s.warnings ?? []).length ? s.warnings.map((w: string, i: number) => <div key={i}>⚠ {w}</div>) : <span className="badge ok">continuous</span>}</td></tr>)}
      {!d.data.statements.length && <tr><td colSpan={9} className="muted">No statements yet.</td></tr>}</tbody></table></div>}
    {sub === "count" && petty && <Counts aid={aid} acc={a} counts={d.data.counts} onChange={reload} />}
    {sub === "docs" && <RecordDocuments kind="CASH_ACCOUNT" refNo={String(aid)} defaultType="BANK_STATEMENT" title="Statements, mandates and letters" />}
  </>;
}

function Workbench({ aid, onChange }: { aid: number; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [q, setQ] = useState("");
  const lines = useApi<any[]>(`/cash/accounts/${aid}/lines?status=UNMATCHED&q=${encodeURIComponent(q)}&limit=400`, [q]);
  const book = useApi<any[]>(`/cash/accounts/${aid}/book?status=OPEN&q=${encodeURIComponent(q)}&limit=400`, [q]);
  const [sl, setSl] = useState<Set<number>>(new Set());
  const [se, setSe] = useState<Set<number>>(new Set());
  const tl = useMemo(() => (lines.data ?? []).filter((l) => sl.has(l.id)).reduce((s, l) => s + Number(l.amount), 0), [sl, lines.data]);
  const te = useMemo(() => (book.data ?? []).filter((e) => se.has(e.id)).reduce((s, e) => s + Number(e.amount), 0), [se, book.data]);
  const diff = Math.round((tl - te) * 100) / 100;
  const tog = (s: Set<number>, set: (x: Set<number>) => void, id: number) => { const x = new Set(s); x.has(id) ? x.delete(id) : x.add(id); set(x); };
  const ok = sl.size > 0 && se.size > 0 && diff === 0 && !(sl.size > 1 && se.size > 1);
  return <>
    <div className="card filters"><div className="filter-row">
      <input placeholder="Find a reference, name or amount on both sides" value={q} onChange={(e) => setQ(e.target.value)} style={{ minWidth: 320 }} />
      <span className="small-note">Tick a statement line and the cash book entries that make it up (or the other way round): the totals must agree to the cent.</span>
    </div></div>
    <div className="sticky-bar card" style={{ position: "sticky", top: 0, zIndex: 3, marginBottom: 8, display: "flex", gap: 16, alignItems: "center" }}>
      <span>Statement <b>{n2(tl)}</b> ({sl.size})</span><span>Cash book <b>{n2(te)}</b> ({se.size})</span>
      <span className={`badge ${diff === 0 && sl.size ? "ok" : "warn"}`}>difference {n2(diff)}</span>
      {can("cash", "add") && <button disabled={!ok} onClick={() => act(() => post(`/cash/accounts/${aid}/match`, { line_ids: [...sl], entry_ids: [...se] }), "Matched", () => { setSl(new Set()); setSe(new Set()); lines.reload(); book.reload(); onChange(); })}>Match</button>}
      {(sl.size > 0 || se.size > 0) && <button className="ghost small" onClick={() => { setSl(new Set()); setSe(new Set()); }}>Clear</button>}
    </div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>On the statement, not in the cash book</b><span className="small-note" style={{ marginLeft: 8 }}>{lines.data?.length ?? "…"}</span></div>
        <table><tbody>{(lines.data ?? []).map((l) => <tr key={l.id} className={sl.has(l.id) ? "sel" : ""} onClick={() => tog(sl, setSl, l.id)} style={{ cursor: "pointer" }}>
          <td style={{ width: 24 }}><input type="checkbox" readOnly checked={sl.has(l.id)} /></td><td className="l" style={{ whiteSpace: "nowrap" }}>{l.book_date}</td>
          <td className="l"><span className="mono">{l.ref}</span><div className="small-note">{(l.payer ? l.payer + " · " : "") + (l.details ?? "").slice(0, 90)}</div></td><td><Amt v={l.amount} /></td></tr>)}
          {lines.data && !lines.data.length && <tr><td className="muted">Every line is matched. </td></tr>}</tbody></table></div>
      <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>In the cash book, not on the statement</b><span className="small-note" style={{ marginLeft: 8 }}>{book.data?.length ?? "…"}</span></div>
        <table><tbody>{(book.data ?? []).map((e) => <tr key={e.id} className={se.has(e.id) ? "sel" : ""} onClick={() => tog(se, setSe, e.id)} style={{ cursor: "pointer" }}>
          <td style={{ width: 24 }}><input type="checkbox" readOnly checked={se.has(e.id)} /></td><td className="l" style={{ whiteSpace: "nowrap" }}>{e.entry_date}</td>
          <td className="l"><span className="mono">{e.ref ?? e.entry_no}</span><div className="small-note">{e.kind_label}{e.counterparty ? ` · ${e.counterparty}` : ""}</div></td><td><Amt v={e.amount} /></td></tr>)}
          {book.data && !book.data.length && <tr><td className="muted">Nothing open in the cash book.</td></tr>}</tbody></table></div>
    </div>
  </>;
}

function Exceptions({ aid, acc, onChange }: { aid: number; acc: any; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [age, setAge] = useState(0);
  const d = useApi<any>(`/cash/accounts/${aid}/exceptions?older_than=${age}`, [age]);
  const [res, setRes] = useState<{ line: any; action: string } | null>(null);
  const done = () => { d.reload(); onChange(); };
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const charges = d.data.lines.filter((l: any) => l.hint === "CHARGE" && !(l.candidates[0]?.score >= 60));
  const postCharges = async () => {
    let n = 0;
    for (const l of charges) { const r = await act(() => post(`/cash/lines/${l.id}/resolve`, { action: "CHARGE", note: l.details })); if (r) n++; else break; }
    act(async () => ({ n }), (r) => `${r.n} bank charge(s) posted and matched`, done);
  };
  return <>
    <div className="card filters"><div className="filter-row">
      {can("cash", "add") && charges.length > 1 && <button className="secondary" onClick={postCharges}>Post the {charges.length} bank charges ({n2(charges.reduce((s: number, l: any) => s + Number(l.amount), 0))})</button>}
      <label className="f">Open for at least<select value={age} onChange={(e) => setAge(Number(e.target.value))}><option value={0}>any time</option><option value={3}>3 days</option><option value={7}>a week</option><option value={30}>a month</option></select></label>
      <span className="small-note">Each line shows its best candidates with the score and why; a deposit of a whole day's receipts is found too. Anything else is explained here and posted.</span>
    </div></div>
    {d.data.lines.map((l: any) => <div key={l.id} className="card" style={{ marginBottom: 8 }}>
      <div className="filter-row" style={{ alignItems: "baseline" }}>
        <b style={{ minWidth: 110 }}><Amt v={l.amount} /></b><span>{l.book_date}</span><span className="mono">{l.ref}</span>
        <span className="small-note" style={{ flex: 1 }}>{l.payer ? `${l.payer} · ` : ""}{l.details}</span>
        <span className={`badge ${l.age_days > 7 ? "bad" : "warn"}`}>{l.age_days} days</span>
        {l.hint && <span className="badge note">looks like {l.hint.toLowerCase()}</span>}
      </div>
      {l.candidates.length > 0 && <div className="filter-row" style={{ gap: 6, marginTop: 6 }}>
        <span className="small-note">Candidates:</span>
        {l.candidates.map((c: any) => <button key={c.entry_id} className="secondary small" disabled={!can("cash", "add")} title={c.why.join(", ")}
          onClick={() => act(() => post(`/cash/accounts/${aid}/match`, { line_ids: [l.id], entry_ids: [c.entry_id] }), "Matched", done)}>
          <span className={`badge ${c.score >= 80 ? "ok" : c.score >= 60 ? "warn" : ""}`}>{c.score}</span> {c.entry_date} {c.ref ?? c.entry_no} {n2(c.amount)}</button>)}
      </div>}
      {l.groups.map((g: any, i: number) => <div key={i} className="filter-row" style={{ gap: 6, marginTop: 6 }}>
        <span className="small-note">{g.why[0]}</span>
        <button className="secondary small" disabled={!can("cash", "add")} onClick={() => act(() => post(`/cash/accounts/${aid}/match`, { line_ids: [l.id], entry_ids: g.entries }), "Matched", done)}>Match all {g.count}</button></div>)}
      {can("cash", "add") && <div className="filter-row" style={{ gap: 6, marginTop: 6 }}>
        {Number(l.amount) < 0 && <button className="ghost small" onClick={() => setRes({ line: l, action: "CHARGE" })}>Bank charge</button>}
        {Number(l.amount) > 0 && <button className="ghost small" onClick={() => setRes({ line: l, action: "INTEREST" })}>Interest</button>}
        {Number(l.amount) > 0 && acc.receipts_channel && <button className="ghost small" onClick={() => setRes({ line: l, action: "CUSTOMER" })}>A customer's payment…</button>}
        {Number(l.amount) > 0 && <button className="ghost small" onClick={() => setRes({ line: l, action: "SUSPENSE" })}>To suspense</button>}
        <button className="ghost small" onClick={() => setRes({ line: l, action: "OTHER" })}>Other…</button>
        <button className="ghost small" onClick={() => setRes({ line: l, action: "IGNORE" })}>Not a movement</button>
      </div>}
    </div>)}
    {!d.data.lines.length && <div className="card info">No exceptions: every statement line is matched or explained.</div>}
    {res && <Resolve {...res} onClose={() => setRes(null)} onDone={() => { setRes(null); done(); }} />}
  </>;
}

const RES_TEXT: Record<string, string> = {
  CHARGE: "Posted to the bank charges account (or the one you choose) and matched.", INTEREST: "Posted to interest income (or the account you choose) and matched.",
  SUSPENSE: "Money no one has identified yet: posted to bank suspense and matched. Clear it later (Suspense tab) to a customer or a ledger account.",
  CUSTOMER: "A receipt is posted to the customer's account in the billing system, then matched here. The account is checked first.",
  OTHER: "Posted against the ledger account you choose (with its department / project) and matched.", IGNORE: "Kept on the statement but left out of the balance (a balance line, a duplicate the bank printed). Say why.",
};

function Resolve({ line, action, onClose, onDone }: { line: any; action: string; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ action });
  return <Modal title={`${n2(line.amount)} on ${line.book_date}`} sub={`${line.ref ?? ""} ${line.details ?? ""}`} onClose={onClose}>
    <p className="small-note">{RES_TEXT[action]}</p>
    {action === "CUSTOMER" && <label className="f">Customer account number<input autoFocus value={f.acc_no ?? ""} onChange={(e) => setF({ ...f, acc_no: e.target.value })} /></label>}
    {["OTHER", "CHARGE", "INTEREST"].includes(action) && <label className="f">Ledger account{action !== "OTHER" ? " (leave blank for the default)" : ""}<input value={f.gl_account_no ?? ""} onChange={(e) => setF({ ...f, gl_account_no: e.target.value })} /></label>}
    {action === "OTHER" && <div className="filter-row"><label className="f">Department<input value={f.department ?? ""} onChange={(e) => setF({ ...f, department: e.target.value })} /></label>
      <label className="f">Project<input value={f.project ?? ""} onChange={(e) => setF({ ...f, project: e.target.value })} /></label></div>}
    <label className="f">Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
    <div className="filter-row" style={{ marginTop: 10 }}><button onClick={() => act(() => post(`/cash/lines/${line.id}/resolve`, f),
      (r) => r.receipt_no ? `Receipt ${r.receipt_no}${r.note ? " — " + r.note : ""}` : "Explained", onDone)}>Confirm</button></div>
  </Modal>;
}

function Lines({ aid, onChange }: { aid: number; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/cash/accounts/${aid}/lines?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  const [grp, setGrp] = useState<number | null>(null);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">every line</option><option value="UNMATCHED">open</option><option value="MATCHED">matched</option><option value="IGNORED">not movements</option></select>
      <input placeholder="Reference, name, amount" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Date</th><th className="l">Reference</th><th className="l">Details</th><th>Amount</th><th>Bank balance</th><th className="l">Status</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((l) => <tr key={l.id}><td className="l">{l.book_date}</td><td className="l mono">{l.ref}</td><td className="l small-note">{l.payer ? `${l.payer} · ` : ""}{l.details}{l.note ? <div>{l.note}</div> : null}</td>
        <td><Amt v={l.amount} /></td><td>{n2(l.balance)}</td><td className="l"><Badge s={l.status} />{l.match_method && <span className="small-note"> {l.match_method.toLowerCase()}{l.match_score ? ` ${l.match_score}` : ""}</span>}</td>
        <td>{l.match_grp && <button className="ghost small" onClick={() => setGrp(l.match_grp)}>Match</button>}
          {l.status === "IGNORED" && can("cash", "add") && <button className="ghost small" onClick={() => act(() => post(`/cash/lines/${l.id}/restore`, {}), "Brought back", () => { d.reload(); onChange(); })}>Bring back</button>}</td></tr>)}
    </tbody></table></div>
    {grp && <MatchView grp={grp} onClose={() => setGrp(null)} onDone={() => { setGrp(null); d.reload(); onChange(); }} />}
  </>;
}

function MatchView({ grp, onClose, onDone }: { grp: number; onClose: () => void; onDone: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/cash/matches/${grp}`);
  const [why, setWhy] = useState("");
  return <Modal title={`Match ${grp}`} sub={d.data ? `${d.data.method.toLowerCase()}${d.data.score ? ` · score ${d.data.score}` : ""} · ${d.data.matched_by} · ${dateTime(d.data.matched_at)}${d.data.note ? ` · ${d.data.note}` : ""}` : ""} onClose={onClose} wide>
    {!d.data ? <Loading /> : <>
      <div className="grid g2">
        <div><h3>Statement</h3>{d.data.lines.map((l: any) => <div key={l.id}>{l.book_date} <span className="mono">{l.ref}</span> <Amt v={l.amount} /></div>)}</div>
        <div><h3>Cash book</h3>{d.data.entries.map((e: any) => <div key={e.id}>{e.entry_date} <span className="mono">{e.ref ?? e.entry_no}</span> <Amt v={e.amount} /></div>)}</div>
      </div>
      {can("cash", "add") && !d.data.undone_at && <div className="filter-row" style={{ marginTop: 12 }}>
        <input placeholder="Why undo it?" value={why} onChange={(e) => setWhy(e.target.value)} style={{ minWidth: 280 }} />
        <button className="secondary" disabled={why.trim().length < 3} onClick={() => act(() => post(`/cash/matches/${grp}/undo`, { reason: why }), "Undone", onDone)}>Undo the match</button></div>}
    </>}
  </Modal>;
}

function Book({ aid, onChange }: { aid: number; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [f, setF] = useState({ status: "", q: "" });
  const d = useApi<any[]>(`/cash/accounts/${aid}/book?status=${f.status}&q=${encodeURIComponent(f.q)}`, [f.status, f.q]);
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">every entry</option><option value="OPEN">not matched</option><option value="MATCHED">matched</option><option value="REVERSED">reversed</option></select>
      <input placeholder="Reference, name, amount" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} />
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Date</th><th className="l">Entry</th><th className="l">What</th><th className="l">From / to</th><th>Amount</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((e) => <tr key={e.id} className={e.status === "REVERSED" ? "muted" : ""}><td className="l">{e.entry_date}</td>
        <td className="l"><span className="mono">{e.entry_no}</span><div className="small-note">{e.ref}</div></td><td className="l">{e.kind_label}<div className="small-note">{e.description}</div></td>
        <td className="l small-note">{e.counterparty}{e.gl_account_no ? ` · ${e.gl_account_no}` : ""}</td><td><Amt v={e.amount} /></td>
        <td className="l">{e.status === "REVERSED" ? <Badge s="REVERSED" /> : e.matched ? <Badge s="MATCHED" /> : <span className="badge">open</span>}{e.cleared_to && <div className="small-note">cleared to {e.cleared_to}</div>}</td>
        <td>{can("cash", "approve") && !e.matched && e.status === "ACTIVE" && ["STATEMENT", "MANUAL"].includes(e.source) && !e.cleared_at &&
          <button className="ghost small" onClick={() => { const r = window.prompt("Why reverse this entry?"); if (r) act(() => post(`/cash/entries/${e.id}/reverse`, { reason: r }), "Reversed", () => { d.reload(); onChange(); }); }}>Reverse</button>}</td></tr>)}
    </tbody></table></div>
  </>;
}

const NOTES = ["1000", "500", "200", "100", "50"];
function Counts({ aid, acc, counts, onChange }: { aid: number; acc: any; counts: any[]; onChange: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const [f, setF] = useState<any>({ notes: {}, witness: "" });
  const total = NOTES.reduce((s, k) => s + Number(k) * Number(f.notes[k] || 0), 0) + Number(f.notes.coins || 0);
  return <div className="grid g2" style={{ alignItems: "start" }}>
    {can("cash", "add") && <div className="card"><h3 style={{ marginTop: 0 }}>Count the cash in {acc.code}</h3>
      {NOTES.map((k) => <label key={k} className="f" style={{ display: "inline-block", width: 110, marginRight: 8 }}>{k}s<input type="number" min={0} value={f.notes[k] ?? ""} onChange={(e) => setF({ ...f, notes: { ...f.notes, [k]: e.target.value } })} /></label>)}
      <label className="f" style={{ display: "inline-block", width: 140 }}>Coins (value)<input type="number" min={0} value={f.notes.coins ?? ""} onChange={(e) => setF({ ...f, notes: { ...f.notes, coins: e.target.value } })} /></label>
      <label className="f">Witness (another person)<input value={f.witness} onChange={(e) => setF({ ...f, witness: e.target.value })} /></label>
      <div className="filter-row" style={{ marginTop: 8 }}><b>Total {n2(total)}</b><button onClick={() => act(() => post(`/cash/accounts/${aid}/counts`, f), (r) => `Counted ${n2(r.total)}: ${Number(r.difference) === 0 ? "agrees with the cash book" : `${Number(r.difference) > 0 ? "over" : "short"} by ${n2(Math.abs(r.difference))}`}`, () => { setF({ notes: {}, witness: "" }); onChange(); })}>Record the count</button></div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Counted</th><th>Cash</th><th>Cash book</th><th>Over / short</th></tr></thead><tbody>
      {counts.map((c: any) => <tr key={c.id}><td className="l">{dateTime(c.counted_at)}<div className="small-note">{c.counted_by}{c.witness ? `, witnessed by ${c.witness}` : ""}</div></td><td>{n2(c.total)}</td><td>{n2(c.book_balance)}</td>
        <td><span className={`badge ${Number(c.difference) === 0 ? "ok" : "bad"}`}>{n2(c.difference)}</span></td></tr>)}
      {!counts.length && <tr><td colSpan={4} className="muted">No counts yet.</td></tr>}</tbody></table></div>
  </div>;
}

// ------------------------------------------------------------------ reconciliations
function Recons({ focus }: { focus: string | null }) {
  const { can, me } = useAuth();
  const act = useAct();
  const accs = useApi<any[]>("/cash/accounts");
  const list = useApi<any[]>("/cash/recons");
  const [aid, setAid] = useState<number | null>(null);
  const [asAt, setAsAt] = useState(today());
  const [note, setNote] = useState("");
  const st = useApi<any>(aid ? `/cash/accounts/${aid}/reconciliation?as_at=${asAt}` : null, [aid, asAt]);
  const [open, setOpen] = useState<number | null>(focus ? Number(focus) : null);
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Account<select value={aid ?? ""} onChange={(e) => setAid(e.target.value ? Number(e.target.value) : null)}><option value="">choose…</option>
        {(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code} — {a.name}</option>)}</select></label>
      <label className="f">As at<input type="date" value={asAt} max={today()} onChange={(e) => setAsAt(e.target.value)} /></label>
    </div></div>
    {aid && !st.data && <><ErrorBox error={st.error} /><Loading /></>}
    {aid && st.data && <div className="card" style={{ marginBottom: 12 }}>
      <ReconStatement s={st.data} />
      {can("cash", "add") && <div className="filter-row" style={{ marginTop: 10 }}>
        <input placeholder={Number(st.data.difference) ? "Explain the difference (required)" : "Note (optional)"} value={note} onChange={(e) => setNote(e.target.value)} style={{ minWidth: 360 }} />
        <button onClick={() => act(() => post(`/cash/accounts/${aid}/recons`, { as_at: asAt, note }), "Sent for sign-off", () => { list.reload(); setNote(""); })}>Send for sign-off</button></div>}
    </div>}
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Reconciliations</b></div><table><thead><tr><th className="l">Account</th><th className="l">As at</th><th>Statement</th><th>Cash book</th><th>Difference</th>
      <th className="l">State</th><th className="l">Prepared</th><th className="l">Signed off</th></tr></thead><tbody>
      {(list.data ?? []).map((r) => <tr key={r.id} className="click" onClick={() => setOpen(r.id)}><td className="l">{r.account_code}</td><td className="l">{r.as_at}</td><td>{n2(r.statement_balance)}</td><td>{n2(r.book_balance)}</td>
        <td><span className={`badge ${Number(r.difference) ? "bad" : "ok"}`}>{n2(r.difference)}</span></td><td className="l"><Badge s={r.status} /></td>
        <td className="l small-note">{r.prepared_by} · {dateTime(r.prepared_at)}</td><td className="l small-note">{r.decided_by ? `${r.decided_by} · ${dateTime(r.decided_at)}` : ""}</td></tr>)}
      {list.data && !list.data.length && <tr><td colSpan={8} className="muted">None yet.</td></tr>}</tbody></table></div>
    {open && <ReconOpen rid={open} mine={(p: string) => p.toLowerCase() === (me?.username ?? "").toLowerCase()} onClose={() => setOpen(null)} onDone={() => { setOpen(null); list.reload(); }} />}
  </>;
}

function ReconStatement({ s }: { s: any }) {
  const rows: [string, any, boolean?][] = s.kind === "COUNT"
    ? [["Cash counted", s.statement_balance], ["Balance per cash book", s.book_balance], ["Over (+) / short (−)", s.difference, true]]
    : [["Balance per statement", s.statement_balance], ["+ money in, in the cash book, not yet on the statement", s.deposits_in_transit],
      ["− money out, in the cash book, not yet on the statement", s.unpresented], ["− money in on the statement, not yet in the cash book", 0 - s.lines_in || 0],
      ["+ money out on the statement, not yet in the cash book", 0 - s.lines_out || 0], ["Adjusted balance", s.adjusted, true], ["Balance per cash book", s.book_balance], ["Difference", s.difference, true]];
  return <>
    <h3 style={{ marginTop: 0 }}>{s.account.code} at {s.as_at}</h3>
    {s.warnings?.map((w: string, i: number) => <div key={i} className="small-note" style={{ color: "var(--warn)" }}>⚠ {w}</div>)}
    <table style={{ maxWidth: 640, marginTop: 8 }}><tbody>{rows.map(([l, v, b]) => <tr key={l}><td className="l" style={{ fontWeight: b ? 700 : 400 }}>{l}</td>
      <td style={{ fontWeight: b ? 700 : 400 }}>{l === "Difference" ? <span className={`badge ${Number(v) ? "bad" : "ok"}`}>{n2(v)}</span> : <Amt v={v} />}</td></tr>)}</tbody></table>
    <div className="grid g2" style={{ marginTop: 10, alignItems: "start" }}>
      <ItemList title="Cash book items not on the statement" items={s.open_entries} date="entry_date" text={(e) => `${e.ref ?? e.entry_no} · ${e.description ?? e.counterparty ?? ""}`} />
      {s.kind !== "COUNT" && <ItemList title="Statement items not in the cash book" items={s.open_lines} date="book_date" text={(l) => `${l.ref ?? ""} · ${l.details ?? ""}`} />}
    </div>
  </>;
}

const ItemList = ({ title, items, date, text }: { title: string; items: any[]; date: string; text: (x: any) => string }) =>
  <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>{title}</b><span className="small-note" style={{ marginLeft: 8 }}>{items.length}</span></div>
    <table><tbody>{items.slice(0, 300).map((x) => <tr key={x.id}><td className="l" style={{ whiteSpace: "nowrap" }}>{x[date]}</td><td className="l small-note">{text(x).slice(0, 110)}</td><td><Amt v={x.amount} /></td></tr>)}
      {!items.length && <tr><td className="muted">None.</td></tr>}{items.length > 300 && <tr><td colSpan={3} className="small-note">… {items.length - 300} more</td></tr>}</tbody></table></div>;

function ReconOpen({ rid, mine, onClose, onDone }: { rid: number; mine: (p: string) => boolean; onClose: () => void; onDone: () => void }) {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/cash/recons/${rid}`);
  const [note, setNote] = useState("");
  return <Modal title={d.data ? `Reconciliation ${d.data.account_code} at ${d.data.as_at}` : "Reconciliation"} sub={d.data ? `${d.data.status.toLowerCase()} · prepared by ${d.data.prepared_by}${d.data.note ? ` · “${d.data.note}”` : ""}` : ""} onClose={onClose} wide>
    {!d.data ? <Loading /> : <>
      <ReconStatement s={d.data.detail} />
      <div className="filter-row" style={{ marginTop: 10 }}>
        <button className="secondary small" onClick={() => openTab(`/cash/recons/${rid}/pdf`)}><Icon name="printer" /> PDF</button>
        {d.data.status === "SUBMITTED" && can("cash", "approve") && !mine(d.data.prepared_by) && <>
          <input placeholder="Note (a reason is needed to reject)" value={note} onChange={(e) => setNote(e.target.value)} style={{ minWidth: 280 }} />
          <button onClick={() => act(() => post(`/cash/recons/${rid}/approve`, { note }), "Signed off and filed", onDone)}>Sign off</button>
          <button className="secondary" disabled={!note.trim()} onClick={() => act(() => post(`/cash/recons/${rid}/reject`, { note }), "Sent back", onDone)}>Send back</button></>}
        {d.data.status === "SUBMITTED" && mine(d.data.prepared_by) && <span className="small-note">You prepared it: another person signs it off.</span>}
      </div>
      {d.data.documents > 0 && <RecordDocuments kind="CASH_RECON" refNo={String(rid)} title="Filed" readOnly compact />}
    </>}
  </Modal>;
}

// ------------------------------------------------------------------ transfers
function Transfers() {
  const { can, me } = useAuth();
  const act = useAct();
  const [status, setStatus] = useState("");
  const d = useApi<any[]>(`/cash/transfers?status=${status}`, [status]);
  const accs = useApi<any[]>("/cash/accounts");
  const [f, setF] = useState<any>({ transfer_date: today() });
  const mine = (p: string) => p.toLowerCase() === (me?.username ?? "").toLowerCase();
  return <>
    {can("cash", "add") && <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>Ask for a transfer</h3><div className="filter-row">
      {(["from_account", "to_account"] as const).map((k) => <label key={k} className="f">{k === "from_account" ? "From" : "To"}<select value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })}><option value="">choose…</option>
        {(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code} ({n0(a.book_balance)})</option>)}</select></label>)}
      <label className="f">Amount<input type="number" value={f.amount ?? ""} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
      <label className="f">Date<input type="date" value={f.transfer_date} onChange={(e) => setF({ ...f, transfer_date: e.target.value })} /></label>
      <label className="f" style={{ flex: 1 }}>What for<input value={f.reason ?? ""} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
      <button onClick={() => act(() => post("/cash/transfers", f), (r) => `${r.transfer_no} waiting for approval`, () => { setF({ transfer_date: today() }); d.reload(); })}>Ask</button>
    </div></div>}
    <div className="card filters"><div className="filter-row"><select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">all</option><option value="REQUESTED">waiting</option><option value="DONE">done</option><option value="REJECTED">rejected</option></select></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Transfer</th><th className="l">From → to</th><th>Amount</th><th className="l">What for</th><th className="l">State</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((t) => <tr key={t.id}><td className="l mono">{t.transfer_no}<div className="small-note">{t.transfer_date}</div></td><td className="l">{t.from_code} → {t.to_code}</td><td>{n2(t.amount)}</td>
        <td className="l small-note">{t.reason}<div>asked by {t.requested_by}{t.decided_by ? ` · decided by ${t.decided_by}` : ""}{t.decision_note ? ` — ${t.decision_note}` : ""}</div></td><td className="l"><Badge s={t.status} /></td>
        <td style={{ whiteSpace: "nowrap" }}>{t.status === "REQUESTED" && (mine(t.requested_by)
          ? <button className="ghost small" onClick={() => act(() => post(`/cash/transfers/${t.id}/cancel`, {}), "Cancelled", d.reload)}>Cancel</button>
          : can("cash", "approve") && <><button className="small" onClick={() => act(() => post(`/cash/transfers/${t.id}/approve`, {}), "Done: both cash books and the ledger updated", d.reload)}>Approve</button>
            <button className="ghost small" onClick={() => { const r = window.prompt("Why reject?"); if (r) act(() => post(`/cash/transfers/${t.id}/reject`, { note: r }), "Rejected", d.reload); }}>Reject</button></>)}</td></tr>)}
    </tbody></table></div>
  </>;
}

// ------------------------------------------------------------------ petty cash
function Petty({ focus }: { focus: string | null }) {
  const { can } = useAuth();
  const act = useAct();
  const accs = useApi<any[]>("/cash/accounts");
  const boxes = (accs.data ?? []).filter((a) => a.kind === "PETTY_CASH");
  const [aid, setAid] = useState<number | null>(null);
  const box = aid ?? boxes[0]?.id ?? null;
  const b = useApi<any>(box ? `/cash/petty/box/${box}` : null, [box]);
  const list = useApi<any[]>(box ? `/cash/petty?account_id=${box}` : null, [box]);
  const [nv, setNv] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [from, setFrom] = useState("");
  if (accs.data && !boxes.length) return <div className="card info">No petty cash boxes yet: add one under Set-up (kind petty cash, with a custodian and a float).</div>;
  const focusRow = focus ? (list.data ?? []).find((v) => v.voucher_no === focus) : null;
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f">Box<select value={box ?? ""} onChange={(e) => setAid(Number(e.target.value))}>{boxes.map((a) => <option key={a.id} value={a.id}>{a.code} — {a.name}</option>)}</select></label>
      {b.data && <><Stat label="In the box" value={n2(b.data.balance)} hint={`float ${n0(b.data.float)}`} tone={Number(b.data.to_top_up) > Number(b.data.float) * 0.75 ? "bad" : undefined} />
        <Stat label="Spent since the last top-up" value={n2(b.data.to_top_up)} hint={`${b.data.pending.n} voucher(s) waiting (${n0(b.data.pending.s)})`} /></>}
      {can("cash", "add") && <button onClick={() => setNv(true)}><Icon name="plus" /> New voucher</button>}
      {can("cash", "add") && b.data && Number(b.data.to_top_up) > 0 && <span className="filter-row"><select value={from} onChange={(e) => setFrom(e.target.value)}><option value="">top up from…</option>
        {(accs.data ?? []).filter((a) => a.kind !== "PETTY_CASH").map((a) => <option key={a.id} value={a.id}>{a.code}</option>)}</select>
        <button className="secondary" disabled={!from} onClick={() => act(() => post(`/cash/petty/box/${box}/top-up`, { from_account: Number(from) }), (r) => `Top-up ${r.transfer_no} of ${n2(r.amount)} waiting for approval`, b.reload)}>Ask for the top-up</button></span>}
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Voucher</th><th className="l">Paid to</th><th>Amount</th><th className="l">Receipts</th><th className="l">State</th></tr></thead><tbody>
      {(list.data ?? []).map((v) => <tr key={v.id} className="click" onClick={() => setOpen(v.id)}><td className="l mono">{v.voucher_no}<div className="small-note">{v.voucher_date} · {v.requested_by}</div></td>
        <td className="l">{v.payee}<div className="small-note">{v.lines.map((l: any) => l.memo || l.account_no).join("; ")}</div></td><td>{n2(v.total)}</td>
        <td className="l">{v.documents ? <span className="badge ok">{v.documents}</span> : <span className="badge warn">none</span>}</td><td className="l"><Badge s={v.status} /></td></tr>)}</tbody></table></div>
    {nv && box && <VoucherNew box={box} onClose={() => setNv(false)} onDone={() => { setNv(false); list.reload(); b.reload(); }} />}
    {(open || focusRow) && <VoucherOpen vid={open ?? focusRow.id} onClose={() => setOpen(null)} onDone={() => { setOpen(null); list.reload(); b.reload(); }} />}
  </>;
}

function LinesEditor({ lines, set }: { lines: any[]; set: (l: any[]) => void }) {
  const upd = (i: number, k: string, v: string) => set(lines.map((l, j) => (j === i ? { ...l, [k]: v } : l)));
  return <>
    <table><thead><tr><th className="l">Expense account</th><th className="l">What</th><th className="l">Department</th><th className="l">Project</th><th>Amount</th><th /></tr></thead><tbody>
      {lines.map((l, i) => <tr key={i}>{["account_no", "memo", "department", "project"].map((k) => <td key={k} className="l"><input value={l[k] ?? ""} onChange={(e) => upd(i, k, e.target.value)} style={{ width: k === "memo" ? 200 : 110 }} /></td>)}
        <td><input type="number" value={l.amount ?? ""} onChange={(e) => upd(i, "amount", e.target.value)} style={{ width: 110 }} /></td>
        <td>{lines.length > 1 && <button className="ghost small" onClick={() => set(lines.filter((_, j) => j !== i))}><Icon name="x" /></button>}</td></tr>)}</tbody></table>
    <div className="filter-row"><button className="ghost small" onClick={() => set([...lines, {}])}><Icon name="plus" /> Line</button>
      <b style={{ marginLeft: "auto" }}>Total {n2(lines.reduce((s, l) => s + Number(l.amount || 0), 0))}</b></div>
  </>;
}

function VoucherNew({ box, onClose, onDone }: { box: number; onClose: () => void; onDone: () => void }) {
  const act = useAct();
  const [f, setF] = useState<any>({ account_id: box, voucher_date: today(), payee: "", lines: [{}] });
  return <Modal title="Petty cash voucher" sub="Attach the receipts after saving; another person approves, then the cash is paid out." onClose={onClose} wide>
    <div className="filter-row"><label className="f" style={{ flex: 1 }}>Paid to<input value={f.payee} onChange={(e) => setF({ ...f, payee: e.target.value })} /></label>
      <label className="f">Date<input type="date" value={f.voucher_date} onChange={(e) => setF({ ...f, voucher_date: e.target.value })} /></label></div>
    <LinesEditor lines={f.lines} set={(lines) => setF({ ...f, lines })} />
    <div className="filter-row" style={{ marginTop: 10 }}><button onClick={() => act(() => post("/cash/petty", f), (r) => `${r.voucher_no} raised: attach the receipts`, onDone)}>Raise the voucher</button></div>
  </Modal>;
}

function VoucherOpen({ vid, onClose, onDone }: { vid: number; onClose: () => void; onDone: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(`/cash/petty/${vid}`);
  if (!d.data) return <Modal title="Voucher" onClose={onClose}><Loading /></Modal>;
  const v = d.data;
  const same = (p?: string) => (p ?? "").toLowerCase() === (me?.username ?? "").toLowerCase();
  return <Modal title={`${v.voucher_no}: ${v.payee}`} sub={`${v.account_code} · ${v.voucher_date} · raised by ${v.requested_by} · ${v.status.toLowerCase()}`} onClose={onClose} wide>
    <table><tbody>{v.lines.map((l: any, i: number) => <tr key={i}><td className="l mono">{l.account_no}</td><td className="l">{l.memo}</td><td className="l small-note">{[l.department, l.project].filter(Boolean).join(" · ")}</td><td>{n2(l.amount)}</td></tr>)}
      <tr><td colSpan={3} className="l"><b>Total</b></td><td><b>{n2(v.total)}</b></td></tr></tbody></table>
    <RecordDocuments kind="CASH_PETTY" refNo={v.voucher_no} defaultType="EXPENSE_RECEIPT" title="Receipts" readOnly={v.status !== "SUBMITTED"} onChange={d.reload} compact />
    {v.status === "SUBMITTED" && can("cash", "approve") && !same(v.requested_by) && !same(v.custodian) && <div className="filter-row" style={{ marginTop: 10 }}>
      <button disabled={!v.documents} title={v.documents ? "" : "Attach the receipts first"} onClick={() => act(() => post(`/cash/petty/${vid}/approve`, {}), "Approved and paid", onDone)}>Approve and pay</button>
      <button className="secondary" onClick={() => { const r = window.prompt("Why reject?"); if (r) act(() => post(`/cash/petty/${vid}/reject`, { note: r }), "Rejected", onDone); }}>Reject</button></div>}
    {v.decided_by && <p className="small-note">{v.status.toLowerCase()} by {v.decided_by}, {dateTime(v.decided_at)}{v.decision_note ? ` — ${v.decision_note}` : ""}</p>}
  </Modal>;
}

// ------------------------------------------------------------------ imprests
function Imprests({ focus }: { focus: string | null }) {
  const [status, setStatus] = useState("OUTSTANDING");
  const d = useApi<any[]>(`/cash/imprests?status=${status}`, [status]);
  const [open, setOpen] = useState<number | null>(null);
  const focusRow = focus ? (d.data ?? []).find((i) => i.imprest_no === focus) : null;
  return <>
    <div className="card filters"><div className="filter-row">
      <select value={status} onChange={(e) => setStatus(e.target.value)}>{[["OUTSTANDING", "outstanding"], ["REQUESTED", "asked for"], ["APPROVED", "approved, to pay out"], ["ISSUED", "out with staff"],
        ["SURRENDER_SUBMITTED", "surrendered, to accept"], ["CLOSED", "closed"], ["", "all"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
      <span className="small-note">Staff ask for imprests under My imprests (also on the phone). No second imprest while one is outstanding.</span>
    </div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Imprest</th><th className="l">Holder</th><th className="l">Purpose</th><th>Amount</th><th className="l">Surrender by</th><th className="l">State</th></tr></thead><tbody>
      {(d.data ?? []).map((i) => <tr key={i.id} className="click" onClick={() => setOpen(i.id)}><td className="l mono">{i.imprest_no}</td><td className="l">{i.holder}</td><td className="l small-note">{i.purpose.slice(0, 90)}</td>
        <td>{n2(i.amount)}</td><td className="l">{i.due_on}{i.overdue && <span className="badge bad" style={{ marginLeft: 6 }}>{i.days_past_due} days late</span>}</td><td className="l"><Badge s={i.status} /></td></tr>)}
      {d.data && !d.data.length && <tr><td colSpan={6} className="muted">None.</td></tr>}</tbody></table></div>
    {(open || focusRow) && <ImprestOpen iid={open ?? focusRow.id} office onClose={() => setOpen(null)} onDone={() => { setOpen(null); d.reload(); }} />}
  </>;
}

const STEPS = ["REQUESTED", "APPROVED", "ISSUED", "SURRENDER_SUBMITTED", "CLOSED"];
function ImprestOpen({ iid, office, onClose, onDone }: { iid: number; office?: boolean; onClose: () => void; onDone: () => void }) {
  const { can, me } = useAuth();
  const act = useAct();
  const d = useApi<any>(office ? `/cash/imprests/${iid}` : `/cash/my/imprests/${iid}`);
  const accs = useApi<any[]>(office ? "/cash/accounts" : null);
  const [pay, setPay] = useState("");
  const [sur, setSur] = useState<any>({ lines: [{}], cash_returned: "" });
  if (!d.data) return <Modal title="Imprest" onClose={onClose}><Loading /></Modal>;
  const i = d.data;
  const holder = i.holder.toLowerCase() === (me?.username ?? "").toLowerCase();
  const spent = sur.lines.reduce((s: number, l: any) => s + Number(l.amount || 0), 0);
  const step = STEPS.indexOf(i.status);
  return <Modal title={`${i.imprest_no}: ${n2(i.amount)}`} sub={`${i.holder} · surrender by ${i.due_on}${i.overdue_days ? ` · ${i.overdue_days} days late` : ""}`} onClose={onClose} wide>
    <div className="filter-row" style={{ gap: 4, marginBottom: 8 }}>{STEPS.map((s, k) => <span key={s} className={`badge ${k < step || i.status === "CLOSED" ? "ok" : k === step ? "warn" : ""}`}>{s.toLowerCase().replace(/_/g, " ")}</span>)}
      {["REJECTED", "CANCELLED"].includes(i.status) && <Badge s={i.status} />}</div>
    <p>{i.purpose}</p>
    <div className="small-note">{i.approved_by && `Approved by ${i.approved_by}, ${dateTime(i.approved_at)}. `}{i.issued_by && `Paid from ${i.paid_from_code} by ${i.issued_by}, ${dateTime(i.issued_at)}. `}
      {i.closed_by && `Closed by ${i.closed_by}, ${dateTime(i.closed_at)}. `}{i.decision_note}</div>
    {i.surrender_lines && <><h3>Surrender</h3><table><tbody>{i.surrender_lines.map((l: any, k: number) => <tr key={k}><td className="l mono">{l.account_no}</td><td className="l">{l.memo}</td><td>{n2(l.amount)}</td></tr>)}
      <tr><td colSpan={2} className="l">Cash returned{i.returned_to_code ? ` to ${i.returned_to_code}` : ""}</td><td>{n2(i.cash_returned)}</td></tr></tbody></table></>}
    <RecordDocuments kind="CASH_IMPREST" refNo={i.imprest_no} defaultType="EXPENSE_RECEIPT" title="Receipts" readOnly={!["ISSUED", "APPROVED", "REQUESTED"].includes(i.status) || !(holder || office)} onChange={d.reload} compact />
    {office && !holder && can("cash", "approve") && ["REQUESTED", "SURRENDER_SUBMITTED"].includes(i.status) && <div className="filter-row" style={{ marginTop: 10 }}>
      <button onClick={() => act(() => post(i.status === "REQUESTED" ? `/cash/imprests/${iid}/approve` : `/cash/imprests/${iid}/surrender/approve`, {}), i.status === "REQUESTED" ? "Approved: the cashier pays it out" : "Surrender accepted: imprest closed", onDone)}>
        {i.status === "REQUESTED" ? "Approve" : "Accept the surrender"}</button>
      <button className="secondary" onClick={() => { const r = window.prompt(i.status === "REQUESTED" ? "Why reject?" : "What should the holder correct?"); if (r) act(() => post(`/cash/imprests/${iid}/reject`, { note: r }), "Done", onDone); }}>{i.status === "REQUESTED" ? "Reject" : "Send back"}</button></div>}
    {office && !holder && can("cash", "add") && i.status === "APPROVED" && <div className="filter-row" style={{ marginTop: 10 }}>
      <select value={pay} onChange={(e) => setPay(e.target.value)}><option value="">pay from…</option>{(accs.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.code} ({n0(a.book_balance)})</option>)}</select>
      <button disabled={!pay} onClick={() => act(() => post(`/cash/imprests/${iid}/issue`, { paid_from: Number(pay) }), "Paid out", onDone)}>Pay out</button></div>}
    {holder && !office && i.status === "ISSUED" && <div className="card" style={{ marginTop: 10 }}><h3 style={{ marginTop: 0 }}>Surrender</h3>
      <LinesEditor lines={sur.lines} set={(lines) => setSur({ ...sur, lines })} />
      <div className="filter-row"><label className="f">Cash returned<input type="number" value={sur.cash_returned} onChange={(e) => setSur({ ...sur, cash_returned: e.target.value })} /></label>
        <span className={`badge ${Math.abs(spent + Number(sur.cash_returned || 0) - Number(i.amount)) < 0.005 ? "ok" : "warn"}`}>spent + returned = {n2(spent + Number(sur.cash_returned || 0))} of {n2(i.amount)}</span>
        <button onClick={() => act(() => post(`/cash/my/imprests/${iid}/surrender`, sur), "Surrendered: waiting for acceptance", onDone)}>Surrender</button></div></div>}
    {holder && !office && ["REQUESTED", "APPROVED"].includes(i.status) && <button className="secondary" style={{ marginTop: 10 }} onClick={() => act(() => post(`/cash/my/imprests/${iid}/cancel`, {}), "Cancelled", onDone)}>Cancel my request</button>}
  </Modal>;
}

export function MyImprests() {
  const act = useAct();
  const d = useApi<any>("/cash/my/imprests");
  const [f, setF] = useState<any>({ purpose: "", amount: "", due_on: "" });
  const [open, setOpen] = useState<number | null>(null);
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const outstanding = d.data.imprests.find((i: any) => ["REQUESTED", "APPROVED", "ISSUED", "SURRENDER_SUBMITTED"].includes(i.status));
  return <>
    <PageHeader title="My imprests" sub="Ask for a cash advance for official work, then surrender it with the receipts and any cash left over by the date you gave." />
    {outstanding && d.data.one_at_a_time ? <div className="card info">Imprest {outstanding.imprest_no} is {outstanding.status.toLowerCase().replace(/_/g, " ")}: a new one can be asked for once it is closed.</div>
      : <div className="card" style={{ marginBottom: 12 }}><h3 style={{ marginTop: 0 }}>Ask for an imprest</h3>
        <label className="f">Purpose (what, where, how many days)<textarea rows={2} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></label>
        <div className="filter-row"><label className="f">Amount<input type="number" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></label>
          <label className="f">Surrender by<input type="date" min={today()} value={f.due_on} onChange={(e) => setF({ ...f, due_on: e.target.value })} /></label>
          <button onClick={() => act(() => post("/cash/my/imprests", f), (r) => `${r.imprest_no} sent for approval`, () => { setF({ purpose: "", amount: "", due_on: "" }); d.reload(); })}>Send</button></div></div>}
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Imprest</th><th className="l">Purpose</th><th>Amount</th><th className="l">Surrender by</th><th className="l">State</th></tr></thead><tbody>
      {d.data.imprests.map((i: any) => <tr key={i.id} className="click" onClick={() => setOpen(i.id)}><td className="l mono">{i.imprest_no}</td><td className="l small-note">{i.purpose}</td><td>{n2(i.amount)}</td>
        <td className="l">{i.due_on}{i.overdue && <span className="badge bad" style={{ marginLeft: 6 }}>late</span>}</td><td className="l"><Badge s={i.status} /></td></tr>)}
      {!d.data.imprests.length && <tr><td colSpan={5} className="muted">None yet.</td></tr>}</tbody></table></div>
    {open && <ImprestOpen iid={open} onClose={() => setOpen(null)} onDone={() => { setOpen(null); d.reload(); }} />}
  </>;
}

// ------------------------------------------------------------------ suspense
function Suspense() {
  const { can } = useAuth();
  const act = useAct();
  const [all, setAll] = useState(false);
  const d = useApi<any[]>(`/cash/suspense?all=${all}`, [all]);
  const [clr, setClr] = useState<any | null>(null);
  const [f, setF] = useState<any>({});
  const total = (d.data ?? []).filter((e) => !e.cleared_at).reduce((s, e) => s + Number(e.amount), 0);
  return <>
    <div className="card filters"><div className="filter-row"><label><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> include cleared</label>
      <b>Open: KES {n2(total)}</b><span className="small-note">Money in the bank no one has identified yet. Clear it to the customer when they come forward (a receipt is made and the bank's money counts once), or to a ledger account.</span></div></div>
    <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Date</th><th className="l">Account</th><th className="l">Reference</th><th className="l">From</th><th>Amount</th><th>Age</th><th className="l">Cleared</th><th /></tr></thead><tbody>
      {(d.data ?? []).map((e) => <tr key={e.id}><td className="l">{e.entry_date}</td><td className="l">{e.account_code}</td><td className="l mono">{e.ref ?? e.entry_no}<div className="small-note">{e.description}</div></td>
        <td className="l">{e.counterparty}</td><td>{n2(e.amount)}</td><td><span className={`badge ${e.age_days > 30 ? "bad" : e.age_days > 7 ? "warn" : ""}`}>{e.age_days} d</span></td>
        <td className="l small-note">{e.cleared_to ? `${e.cleared_to} · ${e.cleared_by}` : ""}</td>
        <td>{!e.cleared_at && can("cash", "add") && <button className="small secondary" onClick={() => { setClr(e); setF({}); }}>Clear…</button>}</td></tr>)}
      {d.data && !d.data.length && <tr><td colSpan={8} className="muted">Nothing in suspense.</td></tr>}</tbody></table></div>
    {clr && <Modal title={`Clear ${n2(clr.amount)} from suspense`} sub={`${clr.entry_no} · ${clr.ref ?? ""} · ${clr.counterparty ?? ""}`} onClose={() => setClr(null)}>
      <label className="f">To the customer account<input value={f.acc_no ?? ""} onChange={(e) => setF({ acc_no: e.target.value, note: f.note })} placeholder="account number" /></label>
      <div className="small-note" style={{ margin: "4px 0" }}>or</div>
      <label className="f">To the ledger account<input value={f.gl_account_no ?? ""} onChange={(e) => setF({ gl_account_no: e.target.value, note: f.note })} /></label>
      <label className="f">Note<input value={f.note ?? ""} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
      <button style={{ marginTop: 10 }} onClick={() => act(() => post(`/cash/entries/${clr.id}/clear`, f), (r) => r.receipt_no ? `Receipt ${r.receipt_no} made; suspense cleared` : "Cleared", () => { setClr(null); d.reload(); })}>Clear</button>
    </Modal>}
  </>;
}

// ------------------------------------------------------------------ the forecast
function Forecast() {
  const { can } = useAuth();
  const act = useAct();
  const [pct, setPct] = useState(100);
  const d = useApi<any>(`/cash/forecast?collections_pct=${pct}`, [pct]);
  const items = useApi<any[]>("/cash/forecast/items");
  const [f, setF] = useState<any>({ direction: "OUT", schedule: "MONTHLY", category: "PAYROLL" });
  const [wk, setWk] = useState<number | null>(null);
  return <>
    <div className="card filters"><div className="filter-row">
      <label className="f" style={{ minWidth: 300 }}>Customer collections at {pct}% of the usual pattern<input type="range" min={40} max={130} step={5} value={pct} onChange={(e) => setPct(Number(e.target.value))} /></label>
      {d.data && <><Stat label="Cash today" value={n0(d.data.opening)} /><Stat label="Lowest week" value={n0(d.data.lowest.closing)} hint={`week ${d.data.lowest.week}, from ${d.data.lowest.from}`} tone={d.data.below_minimum.length ? "bad" : undefined} />
        <Stat label="In 13 weeks" value={n0(d.data.weeks[d.data.weeks.length - 1].closing)} /></>}
    </div>{d.data?.errors?.map((e: string) => <div key={e} className="small-note" style={{ color: "var(--warn)" }}>⚠ {e}</div>)}</div>
    {!d.data ? <><ErrorBox error={d.error} /><Loading /></> : <>
      <ForecastChart weeks={d.data.weeks} minimum={d.data.minimum} onPick={setWk} />
      <div className="card" style={{ padding: 0, overflowX: "auto" }}><table><thead><tr><th className="l">Week</th>{d.data.weeks.map((w: any) => <th key={w.week} className="click" onClick={() => setWk(w.week)}>{w.from.slice(5)}</th>)}</tr></thead><tbody>
        <tr><td className="l">Opening</td>{d.data.weeks.map((w: any) => <td key={w.week}>{n0(w.opening)}</td>)}</tr>
        {Object.entries(d.data.categories).map(([k, label]: any) => {
          const ins = d.data.weeks.map((w: any) => w.in[k] ?? 0), outs = d.data.weeks.map((w: any) => w.out[k] ?? 0);
          return [ins.some((x: number) => x) && <tr key={k + "i"}><td className="l">+ {label}</td>{ins.map((x: number, i: number) => <td key={i}>{x ? n0(x) : ""}</td>)}</tr>,
            outs.some((x: number) => x) && <tr key={k + "o"}><td className="l">− {label}</td>{outs.map((x: number, i: number) => <td key={i} className="neg">{x ? n0(x) : ""}</td>)}</tr>];
        })}
        <tr><td className="l"><b>Closing</b></td>{d.data.weeks.map((w: any) => <td key={w.week}><b className={w.below_minimum ? "neg" : ""}>{n0(w.closing)}</b></td>)}</tr></tbody></table></div>
      {wk && <Modal title={`Week ${wk}`} sub={`${d.data.weeks[wk - 1].from} to ${d.data.weeks[wk - 1].to}`} onClose={() => setWk(null)}>
        <table><tbody>{d.data.weeks[wk - 1].items.filter((x: any) => x.category !== "COLLECTIONS").map((x: any, i: number) => <tr key={i}><td className="l">{x.date}</td><td className="l">{x.label}</td><td><Amt v={x.amount} /></td></tr>)}
          <tr><td className="l" colSpan={2}>Customer collections (expected)</td><td>{n0(d.data.weeks[wk - 1].in.COLLECTIONS ?? 0)}</td></tr></tbody></table></Modal>}
    </>}
    <div className="card" style={{ padding: 0, marginTop: 12 }}><div className="drill-bar"><b>Known flows</b><span className="small-note" style={{ marginLeft: 8 }}>payroll, power, loans, taxes and anything else finance knows is coming</span></div>
      <table><tbody>{(items.data ?? []).map((it) => <tr key={it.id} className={it.active ? "" : "muted"}><td className="l">{it.label}</td><td className="l">{it.category.toLowerCase()}</td>
        <td className="l">{it.schedule.toLowerCase()}{it.on_date ? ` from ${it.on_date}` : ""}{it.until ? ` until ${it.until}` : ""}</td><td className={it.direction === "OUT" ? "neg" : ""}>{it.direction === "OUT" ? "−" : "+"}{n0(it.amount)}</td>
        <td>{can("cash", "edit") && <button className="ghost small" onClick={() => act(() => del(`/cash/forecast/items/${it.id}`), "Removed", () => { items.reload(); d.reload(); })}><Icon name="x" /></button>}</td></tr>)}</tbody></table>
      {can("cash", "edit") && <div className="filter-row" style={{ padding: 10 }}>
        <input placeholder="Label" value={f.label ?? ""} onChange={(e) => setF({ ...f, label: e.target.value })} />
        <select value={f.direction} onChange={(e) => setF({ ...f, direction: e.target.value })}><option value="OUT">out</option><option value="IN">in</option></select>
        <input type="number" placeholder="Amount" value={f.amount ?? ""} onChange={(e) => setF({ ...f, amount: e.target.value })} style={{ width: 120 }} />
        <select value={f.schedule} onChange={(e) => setF({ ...f, schedule: e.target.value })}><option value="ONCE">once</option><option value="WEEKLY">weekly</option><option value="MONTHLY">monthly</option></select>
        <input type="date" value={f.on_date ?? ""} onChange={(e) => setF({ ...f, on_date: e.target.value })} title="date (once) / first date" />
        <select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>{Object.entries(d.data?.categories ?? {}).filter(([k]) => k !== "COLLECTIONS").map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select>
        <button onClick={() => act(() => post("/cash/forecast/items", f), "Added", () => { setF({ direction: "OUT", schedule: "MONTHLY", category: "PAYROLL" }); items.reload(); d.reload(); })}>Add</button></div>}
    </div>
  </>;
}

/** Weekly money in (above the axis) and out (below), with the closing balance as a line and the minimum as a dashed rule. */
function ForecastChart({ weeks, minimum, onPick }: { weeks: any[]; minimum: number; onPick: (w: number) => void }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 920, H = 280, L = 70, T = 16, B = 34;
  const ins = weeks.map((w) => w.total_in), outs = weeks.map((w) => w.total_out), cl = weeks.map((w) => w.closing);
  const top = Math.max(...ins, ...cl, minimum, 1), bot = Math.min(-Math.max(...outs, 1), ...cl, 0);
  const y = (v: number) => T + ((top - v) / (top - bot)) * (H - T - B);
  const bw = (W - L - 10) / weeks.length;
  const x = (i: number) => L + i * bw + bw / 2;
  const ticks = [bot, bot / 2, 0, top / 2, top];
  return <div className="card" style={{ marginBottom: 12, position: "relative" }}>
    <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }} role="img" aria-label="13-week cash forecast">
      {ticks.map((t, i) => <g key={i}><line x1={L} x2={W - 10} y1={y(t)} y2={y(t)} stroke="#e6eaf0" /><text x={L - 6} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#667085">{n0(Math.round(t / 1000))}k</text></g>)}
      {minimum > 0 && <line x1={L} x2={W - 10} y1={y(minimum)} y2={y(minimum)} stroke="var(--bad)" strokeDasharray="5 4" />}
      {weeks.map((w, i) => <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onClick={() => onPick(w.week)} style={{ cursor: "pointer" }}>
        <rect x={x(i) - bw / 2} y={T} width={bw} height={H - T - B} fill={hover === i ? "rgba(31,95,174,.06)" : "transparent"} />
        <rect x={x(i) - bw * 0.3} y={y(w.total_in)} width={bw * 0.6} height={Math.max(0, y(0) - y(w.total_in))} rx={3} fill="#3b82c4" opacity={0.85} />
        <rect x={x(i) - bw * 0.3} y={y(0) + 2} width={bw * 0.6} height={Math.max(0, y(-w.total_out) - y(0) - 2)} rx={3} fill="#d97706" opacity={0.8} />
        <text x={x(i)} y={H - 12} textAnchor="middle" fontSize="11" fill="#667085">{w.from.slice(5)}</text></g>)}
      <polyline fill="none" stroke="#0f766e" strokeWidth={2} points={weeks.map((w, i) => `${x(i)},${y(w.closing)}`).join(" ")} />
      {weeks.map((w, i) => <circle key={i} cx={x(i)} cy={y(w.closing)} r={4} fill={w.below_minimum ? "var(--bad)" : "#0f766e"} stroke="#fff" strokeWidth={2} />)}
    </svg>
    <div className="filter-row small-note" style={{ gap: 14 }}><span><span className="swatch" style={{ background: "#3b82c4" }} /> money in</span><span><span className="swatch" style={{ background: "#d97706" }} /> money out</span>
      <span><span className="swatch" style={{ background: "#0f766e" }} /> closing cash</span>{minimum > 0 && <span style={{ color: "var(--bad)" }}>- - minimum {n0(minimum)}</span>}<span>click a week for its items</span></div>
    {hover !== null && <div className="chart-tip" style={{ position: "absolute", top: 8, right: 12, background: "#fff", border: "1px solid #e6eaf0", borderRadius: 8, padding: "6px 10px", fontSize: 12 }}>
      <b>Week {weeks[hover].week}</b> from {weeks[hover].from}<br />in {n0(weeks[hover].total_in)} · out {n0(weeks[hover].total_out)}<br />closing <b>{n0(weeks[hover].closing)}</b></div>}
  </div>;
}

// ------------------------------------------------------------------ set-up
const EMPTY = { kind: "BANK", currency: "KES", opening_balance: 0, opening_date: today() };
function Setup() {
  const { can } = useAuth();
  const act = useAct();
  const d = useApi<any[]>("/cash/accounts?all=true");
  const ov = useApi<any>("/cash");
  const s = useApi<any>("/cash/settings");
  const [f, setF] = useState<any | null>(null);
  const [cfg, setCfg] = useState<any | null>(null);
  const ed = can("cash", "edit");
  const fld = (k: string, label: string, type = "text", extra: any = {}) => <label className="f" {...extra}>{label}<input type={type} value={f[k] ?? ""} disabled={!ed} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>;
  return <>
    <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>Cash accounts</b>{ed && <button className="small" style={{ marginLeft: "auto" }} onClick={() => setF({ ...EMPTY })}><Icon name="plus" /> Add</button>}</div>
      <table><thead><tr><th className="l">Code</th><th className="l">Name</th><th className="l">Kind</th><th className="l">Bank / number</th><th className="l">Ledger</th><th className="l">Receipts</th><th className="l">API</th><th>Opening</th></tr></thead><tbody>
        {(d.data ?? []).map((a) => <tr key={a.id} className={`click ${a.active ? "" : "muted"}`} onClick={() => setF({ ...a })}><td className="l mono">{a.code}</td><td className="l">{a.name}</td><td className="l">{a.kind_label}</td>
          <td className="l small-note">{a.bank} {a.account_no}</td><td className="l mono">{a.gl_account_no}<div className="small-note">{a.gl_name}</div></td><td className="l">{a.receipts_channel ?? ""}</td><td className="l">{a.connector ?? ""}</td>
          <td>{n2(a.opening_balance)}<div className="small-note">{a.opening_date}</div></td></tr>)}</tbody></table></div>
    {s.data && <div className="card" style={{ marginTop: 12 }}><h3 style={{ marginTop: 0 }}>Rules</h3>
      {(() => { const c = cfg ?? s.data; const set = (k: string, v: any) => setCfg({ ...c, [k]: v });
        return <><div className="filter-row">
          {[["suspense_account", "Bank suspense account"], ["charges_account", "Bank charges account"], ["interest_account", "Interest income account"], ["imprest_account", "Staff imprests account"]].map(([k, l]) =>
            <label key={k} className="f">{l}<input value={c[k]} disabled={!ed} onChange={(e) => set(k, e.target.value)} /></label>)}</div>
          <div className="filter-row">{[["auto_accept", "Match automatically from score"], ["suggest_from", "Suggest from score"], ["date_window", "Days either side"], ["minimum_cash", "Minimum cash (forecast)"]].map(([k, l]) =>
            <label key={k} className="f">{l}<input type="number" value={c[k]} disabled={!ed} onChange={(e) => set(k, e.target.value)} style={{ width: 120 }} /></label>)}
            {[["receipts_required", "Receipts before approval"], ["imprest_one_at_a_time", "One imprest at a time"]].map(([k, l]) =>
              <label key={k}><input type="checkbox" checked={!!c[k]} disabled={!ed} onChange={(e) => set(k, e.target.checked)} /> {l}</label>)}</div>
          {ed && cfg && <button onClick={() => act(() => put("/cash/settings", cfg), "Saved", () => { setCfg(null); s.reload(); })}>Save the rules</button>}</>; })()}
    </div>}
    {f && <Modal title={f.id ? `${f.code}` : "New cash account"} sub="Each cash account sits in its own ledger account. M-Pesa and bank accounts that take customer receipts mirror them from the billing system." onClose={() => setF(null)} wide>
      <div className="filter-row">{fld("code", "Code")}{fld("name", "Name", "text", { style: { flex: 1 } })}
        <label className="f">Kind<select value={f.kind} disabled={!ed} onChange={(e) => setF({ ...f, kind: e.target.value })}>{Object.entries(ov.data?.kinds ?? {}).map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}</select></label></div>
      <div className="filter-row">{fld("bank", "Bank")}{fld("branch", "Branch")}{fld("account_no", f.kind.startsWith("MPESA") ? "Paybill / till number" : "Account number")}{fld("gl_account_no", "Ledger account")}</div>
      {f.kind === "PETTY_CASH" ? <div className="filter-row">{fld("custodian", "Custodian (username)")}{fld("float_limit", "Float", "number")}{fld("expense_limit", "Most a voucher may spend", "number")}</div>
        : <div className="filter-row">
          <label className="f">Customer receipts land here<select value={f.receipts_channel ?? ""} disabled={!ed} onChange={(e) => setF({ ...f, receipts_channel: e.target.value || null })}><option value="">no</option><option value="MPESA">M-Pesa receipts</option><option value="BANK">bank receipts</option></select></label>
          <label className="f">Statements from the bank's API<select value={f.connector ?? ""} disabled={!ed} onChange={(e) => setF({ ...f, connector: e.target.value || null })}><option value="">no (import files)</option>
            {(ov.data?.connectors ?? []).map((c: string) => <option key={c} value={c}>{c}</option>)}</select></label>
          {fld("low_balance", "Warn below", "number")}</div>}
      <div className="filter-row">{fld("opening_date", "Starts on", "date")}{fld("opening_balance", "Cash book balance that day", "number")}
        {f.kind !== "PETTY_CASH" && fld("statement_opening", "Bank's balance that day (if different)", "number")}
        {f.id && <label><input type="checkbox" checked={f.active} disabled={!ed} onChange={(e) => setF({ ...f, active: e.target.checked })} /> active</label>}</div>
      {ed && <button style={{ marginTop: 10 }} onClick={() => act(() => (f.id ? put(`/cash/accounts/${f.id}`, f) : post("/cash/accounts", f)), "Saved", () => { setF(null); d.reload(); ov.reload(); })}>Save</button>}
    </Modal>}
  </>;
}
