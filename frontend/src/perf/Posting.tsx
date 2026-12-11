/** v4.14–v4.16: the posting engine — billing, receipts and adjustments post to the ledger; rules, journal, trial balance, posted vs Business Central, periods. */
import { Fragment, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, put, qs } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, month, monthShort, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { MONTHS } from "./common";

const STATE: Record<string, [string, string]> = {
  UP_TO_DATE: ["ok", "posted, up to date"], CHANGED: ["warn", "changed since posted"], NOT_POSTED: ["bad", "not posted"], REVERSED: ["warn", "reversed"],
};
const ym = (iso: string) => iso.slice(0, 7);
const fyLabel = (fy: number) => `${fy}/${String(fy + 1).slice(2)}`;
const thisFy = () => { const d = new Date(); return d.getMonth() >= 6 ? d.getFullYear() : d.getFullYear() - 1; };

export default function Posting() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "months";
  return (
    <>
      <PageHeader title="Posting to the ledger"
        sub={<>The posting engine: each month's billing, receipts and adjustments are posted to the general ledger as balanced entries
          (billing: receivable debited, income credited; receipts: M-Pesa or bank debited, receivable credited; adjustments: billing
          adjustments against the receivable) with scheme, zone and department on every line. Re-posting a month that has not changed
          does nothing; a month that changed is posted as a new version that reverses the old one. Posted lines are never edited or deleted, and a closed
          month takes no postings.</>} />
      <Tabs tabs={[["months", "Months to post"], ["bc", "Posted vs Business Central"], ["rules", "Posting rules"], ["jnl", "Journal"],
        ["tb", "Trial balance"], ["periods", "Periods"]]} value={tab} onChange={(t) => setSp({ tab: t }, { replace: true })} />
      {tab === "months" && <SourceMonths src={sp.get("src") ?? "billing"} setSrc={(x) => setSp({ tab: "months", src: x }, { replace: true })} />}
      {tab === "bc" && <VersusBC />}
      {tab === "rules" && <Rules />}
      {tab === "jnl" && <Journal />}
      {tab === "tb" && <TrialBalance />}
      {tab === "periods" && <Periods />}
    </>
  );
}

const SOURCES: [string, string][] = [["billing", "Billing"], ["receipts", "Receipts"], ["adjustments", "Adjustments"]];
const UNIT: Record<string, string> = { billing: "Bill lines", receipts: "Receipts", adjustments: "Adjustments" };

function SourcePick({ value, onChange, only }: { value: string; onChange: (v: string) => void; only?: string[] }) {
  return <label className="f">What<select value={value} onChange={(e) => onChange(e.target.value)}>
    {SOURCES.filter(([k]) => !only || only.includes(k)).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>;
}

// ------------------------------------------------------------------ automatic posting after uploads (v4.16)
function AutoPost() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<{ auto_post: boolean; from: string | null; from_set: boolean; updated_by?: string; updated_at?: string }>("/gl/posting/settings", []);
  const save = async (body: object) => {
    try { await put("/gl/posting/settings", body); d.reload(); notify({ tone: "success", title: "Saved", text: "Automatic posting updated." }); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  if (!d.data) return null;
  const s = d.data, edit = can("gl", "edit");
  return <div className="card info" style={{ display: "flex", gap: 16, alignItems: "center", flexWrap: "wrap" }}>
    <label className="check" style={{ margin: 0 }}><input type="checkbox" checked={s.auto_post} disabled={!edit} onChange={(e) => save({ auto_post: e.target.checked })} />
      <b>Post automatically after each upload</b></label>
    <label className="f" style={{ margin: 0 }}>from<input type="month" value={(s.from ?? "").slice(0, 7)} disabled={!edit}
      onChange={(e) => save({ from: e.target.value || null })} /></label>
    <span className="muted" style={{ fontSize: 12.5, flex: 1, minWidth: 260 }}>
      A billing (sales), receipts (collections) or adjustments file posts the months it covers as soon as it loads; the upload's message says
      what was posted. Months before the start month and closed months are left alone.
      {s.updated_by && <> Changed by {s.updated_by}, {dateTime(s.updated_at)}.</>}</span>
  </div>;
}

// ------------------------------------------------------------------ months to post (per source)
function SourceMonths({ src, setSrc }: { src: string; setSrc: (s: string) => void }) {
  const { can } = useAuth();
  const notify = useNotify();
  const [since, setSince] = useState("");
  const d = useApi<{ since: string; months: any[] }>(`/gl/posting/source/${src}?${qs({ since })}`, [src, since]);
  const [busy, setBusy] = useState<string | null>(null);
  const rows = d.data?.months ?? [];
  const count = (s: string) => rows.filter((r) => r.state === s).length;
  const pending = rows.filter((r) => r.state !== "UP_TO_DATE" && !r.closed).length;
  const suspense = rows.reduce((a, r) => a + Number(r.suspense || 0), 0);
  const run = async (key: string, fn: () => Promise<any>, ok: (r: any) => string) => {
    setBusy(key);
    try { const r = await fn(); notify({ tone: "success", title: "Posted", text: ok(r) }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not posted", text: e.message }); }
    finally { setBusy(null); }
  };
  return (
    <>
      <AutoPost />
      <div className="card filters"><div className="filter-row">
        <SourcePick value={src} onChange={setSrc} />
        <label className="f">From month<input type="month" value={since || (d.data?.since ?? "").slice(0, 7)} onChange={(e) => setSince(e.target.value)} /></label>
        <div className="f" style={{ alignSelf: "end" }}>
          {can("gl", "add") && <button disabled={!pending || !!busy} onClick={() => run("all", () => post(`/gl/posting/source/${src}`, { since: since || d.data?.since }),
            (r) => `${r.posted.length} month(s) posted${r.skipped.length ? `, ${r.skipped.length} closed month(s) skipped` : ""}.`)}>
            <Icon name="check" size={15} /> {busy === "all" ? "Posting…" : `Post ${pending} pending month${pending === 1 ? "" : "s"}`}</button>}
        </div>
      </div></div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading what="Summarising the month" /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Up to date" value={count("UP_TO_DATE")} tone="ok" />
            <Stat label="Changed since posted" value={count("CHANGED")} tone={count("CHANGED") ? "warn" : undefined} hint="re-post to replace the version" />
            <Stat label="Not posted" value={count("NOT_POSTED")} tone={count("NOT_POSTED") ? "bad" : undefined} />
            <Stat label="In suspense" value={n0(suspense)} tone={suspense ? "warn" : undefined} hint="groups without a rule: see Posting rules" />
          </div>
          <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
            <thead><tr><th className="l">Month</th><th>{UNIT[src]}</th><th>Amount</th><th>Posted</th><th>Version</th><th className="l">State</th>
              <th>Suspense</th><th className="l">Posted</th><th /></tr></thead>
            <tbody>{rows.length === 0 && <tr><td colSpan={9} className="l muted">Nothing in these months.</td></tr>}
              {rows.map((r) => {
                const [tone, label] = STATE[r.state] ?? ["", r.state];
                return <tr key={r.period}>
                  <td className="l">{month(r.period)}{r.closed && <span className="badge" style={{ marginLeft: 6 }}>closed</span>}</td>
                  <td>{n0(r.rows)}</td><td>{n0(r.amount)}</td><td>{n0(r.posted_total)}</td><td>{r.version ?? "–"}</td>
                  <td className="l"><span className={`badge ${tone}`}>{label}</span>{r.problem && <div className="muted" style={{ fontSize: 11.5 }}>{r.problem}</div>}</td>
                  <td className={Number(r.suspense) ? "warn-cell" : ""}>{Number(r.suspense) ? n0(r.suspense) : "–"}</td>
                  <td className="l muted" style={{ fontSize: 12 }}>{r.posted_at ? `${dateTime(r.posted_at)} · ${r.posted_by}` : ""}</td>
                  <td>{can("gl", "add") && r.state !== "UP_TO_DATE" && !r.closed &&
                    <button className="ghost small" disabled={!!busy} onClick={() => run(r.period, () => post(`/gl/posting/source/${src}/${ym(r.period)}`),
                      (x) => `${month(r.period)}: version ${x.version}${x.reversed?.length ? ", the previous version reversed" : ""}.`)}>
                      {busy === r.period ? "Posting…" : r.state === "NOT_POSTED" ? "Post" : "Re-post"}</button>}</td>
                </tr>;
              })}</tbody>
          </table></div></div>
        </>)}
    </>);
}

// ------------------------------------------------------------------ posted vs Business Central
function VersusBC() {
  const [fy, setFy] = useState(thisFy() - 1);
  const [src, setSrc] = useState("billing");
  const d = useApi<any>(`/gl/posting/compare?${qs({ fy, source: src })}`, [fy, src]);
  const [open, setOpen] = useState<string | null>(null);
  const c = d.data;
  const tied = (c?.rows ?? []).filter((r: any) => r.bc_total !== null && Math.abs(Number(r.diff)) < 1 && !r.provisional).length;
  const income = (c?.rows ?? []).filter((r: any) => !r.provisional).length;
  return (
    <>
      <div className="card info">Each account a source's rules post to, against the movement in the Business Central trial balance loaded under
        Ledger &amp; PSASB → Trial balance uploads (debit +, credit −). A difference shows a rule to change or a posting Business Central has
        that the source does not. Receipts touch only provisional balance-sheet accounts (M-Pesa, bank, receivable), which have no
        Business Central number yet, so only billing and adjustments can be compared today.</div>
      <div className="card filters"><div className="filter-row">
        <SourcePick value={src} onChange={setSrc} only={["billing", "adjustments"]} />
        <label className="f">Financial year<select value={fy} onChange={(e) => setFy(Number(e.target.value))}>
          {[thisFy(), thisFy() - 1, thisFy() - 2].map((y) => <option key={y} value={y}>FY {fyLabel(y)}</option>)}</select></label>
      </div></div>
      <ErrorBox error={d.error} />
      {!c ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Income accounts that tie" value={`${tied} of ${income}`} tone={tied === income ? "ok" : "warn"} />
            <Stat label="Business Central months loaded" value={c.bc_months.length} />
          </div>
          <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
            <thead><tr><th className="l">Account</th><th className="l">Name</th><th>Posted (ERP)</th><th>Business Central</th><th>Difference</th></tr></thead>
            <tbody>{c.rows.map((r: any) => {
              const bad = r.bc_total !== null && Math.abs(Number(r.diff)) >= 1 && !r.provisional;
              return <Fragment key={r.account_no}>
                <tr className="clickable" onClick={() => setOpen(open === r.account_no ? null : r.account_no)}>
                  <td className="l">{r.account_no}</td>
                  <td className="l">{r.name}{r.provisional && <span className="badge warn" style={{ marginLeft: 6 }}>provisional</span>}</td>
                  <td>{n0(r.erp_total)}</td><td>{r.provisional ? "–" : n0(r.bc_total)}</td>
                  <td className={bad ? "warn-cell" : ""}>{r.provisional ? "–" : Math.abs(Number(r.diff)) < 1 ? <span className="badge ok">ties</span> : n0(r.diff)}</td>
                </tr>
                {open === r.account_no && <tr><td colSpan={5} style={{ padding: 0 }}><table className="month-grid">
                  <thead><tr><th className="l" />{MONTHS.map((m) => <th key={m}>{m}</th>)}</tr></thead>
                  <tbody>
                    <tr><td className="l">Posted</td>{r.erp.map((v: any, i: number) => <td key={i}>{n0(v)}</td>)}</tr>
                    <tr><td className="l">BC</td>{r.bc.map((v: any, i: number) => <td key={i}>{n0(v)}</td>)}</tr>
                    <tr><td className="l">Difference</td>{r.erp.map((v: any, i: number) => {
                      const df = c.bc_months.includes(i) ? Number(v || 0) - Number(r.bc[i] || 0) : null;
                      return <td key={i} className={df !== null && Math.abs(df) >= 1 ? "warn-cell" : ""}>{df === null ? "–" : n0(df)}</td>;
                    })}</tr>
                  </tbody></table></td></tr>}
              </Fragment>;
            })}</tbody>
          </table></div></div>
        </>)}
    </>);
}

// ------------------------------------------------------------------ rules
function Rules() {
  const { can } = useAuth();
  const notify = useNotify();
  const d = useApi<{ rules: any[]; accounts: any[] }>("/gl/posting/rules", []);
  const [r, setR] = useState<any>(null);
  const names = useMemo(() => Object.fromEntries((d.data?.accounts ?? []).map((a) => [a.account_no, a.name])), [d.data]);
  const save = async () => {
    try { await post("/gl/posting/rules", r); setR(null); d.reload(); notify({ tone: "success", title: "Rule saved", text: "Re-post the months it changes." }); }
    catch (e: any) { notify({ tone: "error", title: "Rule not saved", text: e.message }); }
  };
  const acct = (k: string) => <label>{k === "debit_account" ? "Debit account" : "Credit account"}
    <input list="post-accts" value={r[k] ?? ""} onChange={(e) => setR({ ...r, [k]: e.target.value })} />
    <span className="muted" style={{ fontSize: 11.5 }}>{names[r[k]] ?? ""}</span></label>;
  return (
    <>
      <div className="card info">Each group of a month (billing: bill type, customer category, account; receipts: channel M-Pesa or bank; adjustments:
        credit or debit) takes the active rule of its kind with the <b>lowest priority number</b>{" "}
        that matches; an empty field matches anything. The last billing rule sends anything not mapped to suspense. Changing a rule changes the
        months posted after it: re-post them under Months to post. <b>Provisional</b> accounts stand in for Business Central balance-sheet
        accounts not yet in the chart; point the rules at the real numbers once finance gives them.</div>
      {can("gl", "edit") && !r && <button onClick={() => setR({ event_type: "BILLING", priority: 50, debit_account: "P-1200", active: true })}>
        <Icon name="plus" size={15} /> New rule</button>}
      <datalist id="post-accts">{(d.data?.accounts ?? []).map((a) => <option key={a.account_no} value={a.account_no}>{a.name}</option>)}</datalist>
      {r && <div className="card"><div className="form-grid">
        <label>Kind<select value={r.event_type} onChange={(e) => setR({ ...r, event_type: e.target.value })}>
          {["BILLING", "RECEIPT", "ADJUSTMENT"].map((k) => <option key={k}>{k}</option>)}</select></label>
        <label>Channel / type (MPESA, BANK, CR, DR)<input value={r.channel ?? ""} placeholder="any" onChange={(e) => setR({ ...r, channel: e.target.value.toUpperCase() })} /></label>
        <label>Bill type<input value={r.bill_type ?? ""} placeholder="any" onChange={(e) => setR({ ...r, bill_type: e.target.value })} /></label>
        <label>Category (pattern, % = anything)<input value={r.category_like ?? ""} placeholder="any" onChange={(e) => setR({ ...r, category_like: e.target.value })} /></label>
        <label>Customer account<input value={r.acc_no ?? ""} placeholder="any" onChange={(e) => setR({ ...r, acc_no: e.target.value })} /></label>
        <label>Priority<input type="number" value={r.priority} onChange={(e) => setR({ ...r, priority: e.target.value })} /></label>
        {acct("debit_account")}{acct("credit_account")}
        <label style={{ gridColumn: "1 / -1" }}>Note<input value={r.note ?? ""} onChange={(e) => setR({ ...r, note: e.target.value })} /></label>
        <label className="check"><input type="checkbox" checked={r.active} onChange={(e) => setR({ ...r, active: e.target.checked })} /> Active</label>
      </div><div className="actions" style={{ marginTop: 10 }}><button onClick={save}>Save rule</button><button className="secondary" onClick={() => setR(null)}>Cancel</button></div></div>}
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Kind</th><th>Priority</th><th className="l">Channel</th><th className="l">Bill type</th><th className="l">Category</th><th className="l">Account</th>
          <th className="l">Debit</th><th className="l">Credit</th><th className="l">Note</th><th /></tr></thead>
        <tbody>{d.data.rules.map((x) => <tr key={x.id} className={x.active ? "" : "muted"}>
          <td className="l">{x.event_type.toLowerCase()}</td><td>{x.priority}</td><td className="l">{x.channel ?? ""}</td>
          <td className="l">{x.bill_type ?? <i className="muted">any</i>}</td><td className="l">{x.category_like ?? ""}</td><td className="l">{x.acc_no ?? ""}</td>
          <AcctCell no={x.debit_account} name={x.debit_name} provisional={x.debit_provisional} />
          <AcctCell no={x.credit_account} name={x.credit_name} provisional={x.credit_provisional} />
          <td className="l muted" style={{ fontSize: 12 }}>{x.note}{!x.active && " (inactive)"}</td>
          <td>{can("gl", "edit") && <button className="ghost small" onClick={() => setR({ ...x })}>Edit</button>}</td></tr>)}</tbody>
      </table></div></div>}
    </>);
}

function AcctCell({ no, name, provisional }: { no: string; name: string; provisional: boolean }) {
  return <td className="l" style={{ whiteSpace: "normal", minWidth: 150 }}>{no}{provisional && <span className="badge warn" style={{ marginLeft: 4 }}>provisional</span>}
    <div className="muted" style={{ fontSize: 11.5 }}>{name}</div></td>;
}

// ------------------------------------------------------------------ journal
function Journal() {
  const { can } = useAuth();
  const notify = useNotify();
  const [m, setM] = useState("");
  const d = useApi<{ postings: any[] }>(`/gl/posting/journal?${qs({ month: m })}`, [m]);
  const [open, setOpen] = useState<number | null>(null);
  const one = useApi<any>(open ? `/gl/posting/journal/${open}` : null, [open]);
  const [why, setWhy] = useState("");
  const reverse = async (id: number) => {
    try { await post(`/gl/posting/journal/${id}/reverse`, { reason: why }); setWhy(""); d.reload(); one.reload(); notify({ tone: "success", title: "Reversed", text: `Posting ${id} reversed.` }); }
    catch (e: any) { notify({ tone: "error", title: "Not reversed", text: e.message }); }
  };
  return (
    <>
      <div className="card filters"><div className="filter-row">
        <label className="f">Month<input type="month" value={m} onChange={(e) => setM(e.target.value)} /></label>
      </div></div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th>No.</th><th className="l">Month</th><th className="l">Source</th><th>Version</th><th className="l">Kind</th><th className="l">Description</th>
          <th>Amount</th><th className="l">Status</th><th className="l">By</th></tr></thead>
        <tbody>{d.data.postings.length === 0 && <tr><td colSpan={9} className="l muted">Nothing posted yet.</td></tr>}
          {d.data.postings.map((p) => <Fragment key={p.id}>
            <tr className="clickable" onClick={() => setOpen(open === p.id ? null : p.id)}>
              <td>{p.id}</td><td className="l">{month(p.period)}</td><td className="l">{p.source} {p.source_id}</td><td>{p.version}</td>
              <td className="l">{p.kind === "REVERSAL" ? <span className="badge warn">reversal of {p.reverses_id}</span> : "original"}</td>
              <td className="l">{p.description}{p.reason && <div className="muted" style={{ fontSize: 11.5 }}>{p.reason}</div>}</td>
              <td>{n0(p.total)}</td>
              <td className="l">{p.kind === "ORIGINAL" && <span className={`badge ${p.status === "POSTED" ? "ok" : "warn"}`}>{p.status.toLowerCase()}</span>}</td>
              <td className="l muted" style={{ fontSize: 12 }}>{p.created_by} · {dateTime(p.created_at)}</td>
            </tr>
            {open === p.id && <tr><td colSpan={9} style={{ padding: "6px 10px" }}>
              {!one.data ? <Loading /> : <>
                <table><thead><tr><th>Line</th><th className="l">Account</th><th>Debit</th><th>Credit</th><th className="l">Scheme</th><th className="l">Zone</th>
                  <th className="l">Department</th><th className="l">Bill type</th></tr></thead>
                  <tbody>{one.data.lines.map((l: any) => <tr key={l.line}>
                    <td>{l.line}</td><td className="l">{l.account_no} <span className="muted">{l.account_name}</span></td>
                    <td>{Number(l.debit) ? n2(l.debit) : ""}</td><td>{Number(l.credit) ? n2(l.credit) : ""}</td>
                    <td className="l">{l.scheme}</td><td className="l">{l.zone}</td><td className="l">{l.department}</td><td className="l">{l.bill_type}</td></tr>)}</tbody></table>
                {can("gl", "approve") && one.data.kind === "ORIGINAL" && one.data.status === "POSTED" &&
                  <div className="filter-row" style={{ marginTop: 8 }}>
                    <label className="f" style={{ flex: 1 }}>Reason for reversing<input value={why} onChange={(e) => setWhy(e.target.value)} /></label>
                    <button className="secondary" disabled={!why.trim()} onClick={() => reverse(p.id)} style={{ alignSelf: "end" }}>Reverse posting</button></div>}
              </>}</td></tr>}
          </Fragment>)}</tbody>
      </table></div></div>}
    </>);
}

// ------------------------------------------------------------------ trial balance
function TrialBalance() {
  const fy = thisFy();
  const [from, setFrom] = useState(`${fy}-07`);
  const [to, setTo] = useState(new Date().toISOString().slice(0, 7));
  const [by, setBy] = useState("");
  const d = useApi<{ rows: any[] }>(`/gl/posting/trial-balance?${qs({ date_from: from, date_to: to, by })}`, [from, to, by]);
  const rows = d.data?.rows ?? [];
  const dr = rows.reduce((a, r) => a + Number(r.debit), 0), cr = rows.reduce((a, r) => a + Number(r.credit), 0);
  return (
    <>
      <div className="card filters"><div className="filter-row">
        <label className="f">From<input type="month" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="f">To<input type="month" value={to} onChange={(e) => setTo(e.target.value)} /></label>
        <label className="f">Split by<select value={by} onChange={(e) => setBy(e.target.value)}>
          <option value="">account only</option>{["scheme", "zone", "department", "bill_type"].map((k) => <option key={k} value={k}>{k.replace("_", " ")}</option>)}</select></label>
      </div></div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th>{by && <th className="l">{by.replace("_", " ")}</th>}<th>Debit</th><th>Credit</th><th>Net</th></tr></thead>
        <tbody>{rows.length === 0 && <tr><td colSpan={6} className="l muted">Nothing posted in these months.</td></tr>}
          {rows.map((r, i) => <tr key={i}><td className="l">{r.account_no}</td><td className="l">{r.name}{r.provisional && <span className="badge warn" style={{ marginLeft: 6 }}>provisional</span>}</td>
            {by && <td className="l">{r[by] ?? "–"}</td>}<td>{n2(r.debit)}</td><td>{n2(r.credit)}</td><td>{n2(r.net)}</td></tr>)}
          <tr className="total"><td className="l" colSpan={by ? 3 : 2}>Total {Math.abs(dr - cr) < 0.005 ? <span className="badge ok">balanced</span> : <span className="badge bad">out of balance</span>}</td>
            <td>{n2(dr)}</td><td>{n2(cr)}</td><td>{n2(dr - cr)}</td></tr></tbody>
      </table></div></div>}
    </>);
}

// ------------------------------------------------------------------ periods
function Periods() {
  const d = useApi<{ periods: any[] }>("/gl/posting/periods", []);
  return (
    <>
      <div className="card info">Months are closed and reopened in <Link to="/finance/ledger?tab=close"><b>General ledger → Period close &amp; year-end</b></Link>, which runs
        the close checklist first (sources posted, journals approved, suspense cleared, ledger balanced). A closed month takes no postings and no reversals.</div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Month</th><th className="l">Status</th><th>Postings</th><th className="l">Changed</th></tr></thead>
        <tbody>{d.data.periods.length === 0 && <tr><td colSpan={4} className="l muted">Nothing posted yet; every month is open.</td></tr>}
          {d.data.periods.map((p) => <tr key={p.period}>
            <td className="l">{month(p.period)}</td>
            <td className="l"><span className={`badge ${p.status === "CLOSED" ? "info" : "ok"}`}>{p.status.toLowerCase()}</span></td>
            <td>{n0(p.postings)}</td><td className="l muted" style={{ fontSize: 12 }}>{p.changed_by ? `${p.changed_by} · ${dateTime(p.changed_at)}` : ""}</td></tr>)}</tbody>
      </table></div></div>}
    </>);
}
