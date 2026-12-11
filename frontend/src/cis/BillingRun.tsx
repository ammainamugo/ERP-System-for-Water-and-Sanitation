import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, kes, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { Status, UserBox } from "./common";
import { EstimatedBilling } from "./M2C";

const BASIS: Record<string, string> = {
  ACTUAL: "Read (within range or accepted)", ESTIMATE: "On average (decided)", NO_READING: "Not read: on average",
  UNDECIDED: "Waiting for a decision: on average", ASSESSED: "Sewer only: assessed volume",
};
const STEPS: [string, string][] = [["READING", "Readings & screening"], ["DRAFT", "Draft priced"], ["CONTROLS", "Bill controls"], ["BILLED", "Approved & posted"], ["DISPATCHED", "Dispatched"]];

export default function BillingRun() {
  const notify = useNotify();
  const [sp] = useSearchParams();
  const cycles = useApi<any[]>("/cis/cycles");
  const [period, setPeriod] = useState(sp.get("period") ?? "");
  useEffect(() => { if (cycles.data?.length && !period) setPeriod(cycles.data[0].period); }, [cycles.data]);
  const sum = useApi<any>(period ? `/cis/billing/${period}` : null, [period]);
  const [basis, setBasis] = useState("");
  const [q, setQ] = useState("");
  const rows = useApi<any[]>(period && sum.data?.totals?.n ? `/cis/billing/${period}/drafts?${qs({ basis, q })}` : null, [period, basis, q, sum.data?.totals?.n]);
  const trail = useApi<any[]>(period ? `/cis/billing/${period}/trail` : null, [period, sum.data]);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState("drafts");
  const ctl = useApi<any>(period && sum.data?.cycle?.status === "DRAFT" ? `/cis/billing/${period}/controls` : null, [period, sum.data]);
  const s = sum.data, cyc = s?.cycle;
  const t = s?.totals;

  const draft = async () => {
    setBusy(true);
    try { await post(`/cis/billing/${period}/draft`); notify({ tone: "success", title: "Draft bills computed" }); sum.reload(); cycles.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Could not compute the bills", text: e.message }); }
    setBusy(false);
  };
  const approve = async () => {
    const und = s?.undecided ?? 0;
    if (!window.confirm(`Approve ${n0(t.billed)} bills totalling ${kes(t.total)} for ${month(period)}?${und ? `\n\n${und} reading(s) still waiting for a decision will be billed on average.` : ""}\n\nInvoices will be numbered and issued, and the month closes for readings.`)) return;
    setBusy(true);
    try { const r = await post(`/cis/billing/${period}/approve`, { estimate_undecided: und > 0 });
      if (r.status === "AWAITING_APPROVAL") { sum.reload(); setBusy(false); return; }
      notify({ tone: "success", title: `${n0(r.invoices)} invoices posted`, text: `${(r.trueup_credit_notes ?? []).length} true-up credit note(s) sent for approval${(r.trueup_failed ?? []).length ? `; ${r.trueup_failed.length} could not be raised (see the trail)` : ""}` }); sum.reload(); cycles.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not approved", text: e.message }); }
    setBusy(false);
  };
  const chg = t && s.previous?.total ? (t.total - s.previous.total) / s.previous.total : null;
  const step = !cyc ? 0 : cyc.dispatched_at ? 4 : cyc.status === "BILLED" ? 3 : cyc.status === "DRAFT" ? (cyc.controls_signed_by || (ctl.data && !ctl.data.needs_signoff) ? 2 : 1) : 0;
  const sign = async () => {
    const note = window.prompt("Explain the variances you are signing off (kept with the bill run):");
    if (!note) return;
    try { await post(`/cis/billing/${period}/controls/sign`, { note }); notify({ tone: "success", title: "Bill controls signed off" }); sum.reload(); ctl.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not signed", text: e.message }); }
  };
  const dispatch = async () => {
    setBusy(true);
    try { const r = await post(`/cis/billing/${period}/dispatch`); notify({ tone: "success", title: `${n0(r.sms)} bill SMS queued` }); sum.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not dispatched", text: e.message }); }
    setBusy(false);
  };

  return (
    <>
      <PageHeader title="Bill run"
        sub="Draft → bill controls → approve → post → dispatch. Drafts are priced with the tariff of the month but numbered only when posted; numbers are gapless per series (BILL, SW)."
        actions={<UserBox />} />
      <div className="toolbar">
        <label className="f">Month<select value={period} onChange={(e) => setPeriod(e.target.value)}>
          {(cycles.data ?? []).map((c) => <option key={c.period} value={c.period}>{month(c.period)} · {c.status.toLowerCase()}</option>)}
        </select></label>
        {cyc && <Status s={cyc.status} />}
        <span className="spacer" />
        <Link to="/cis/readings"><button className="ghost">← Reading workbench</button></Link>
        <button className="secondary" disabled={!cyc || cyc.status === "BILLED" || busy} onClick={draft}><Icon name="chart" size={15} /> {cyc?.status === "DRAFT" ? "Compute again" : "Compute draft bills"}</button>
        <button disabled={cyc?.status !== "DRAFT" || busy || (ctl.data?.needs_signoff && !cyc?.controls_signed_by)} onClick={approve}><Icon name="check" size={15} /> Approve & post</button>
        <button className="secondary" disabled={cyc?.status !== "BILLED" || busy} onClick={dispatch}><Icon name="send" size={15} /> {cyc?.dispatched_at ? "Send to the rest" : "Dispatch bills"}</button>
      </div>
      <ErrorBox error={cycles.error || sum.error} />
      {!cycles.data ? <Loading /> : !cycles.data.length ? <div className="card">Open a month in the <Link to="/cis/readings">Reading workbench</Link> first.</div> : !s ? <Loading /> : (
        <>
          <div className="steps">{STEPS.map(([k, l], i) => <div key={k} className={`step ${i < step ? "done" : i === step ? "on" : ""}`}><span>{i + 1}</span>{l}</div>)}</div>
          {cyc?.status === "DRAFT" && ctl.data && <div className={`card controls ${ctl.data.needs_signoff && !cyc.controls_signed_by ? "warn" : ""}`}>
            <div className="drill-bar" style={{ padding: 0, border: 0 }}><b>Bill controls</b> <span className="small-note">vs {month(ctl.data.compared_with)} ({ctl.data.source}) · tolerance ±{ctl.data.tolerance_pct}%</span><span className="spacer" />
              {cyc.controls_signed_by ? <span className="badge ok">signed by {cyc.controls_signed_by}: {cyc.controls_note}</span> : ctl.data.needs_signoff ? <button className="small" onClick={sign}>Sign off the variances</button> : <span className="badge ok">within tolerance</span>}</div>
            <table className="mini"><thead><tr><th className="l">Control</th><th>This cycle</th><th>Last cycle</th><th>Change</th></tr></thead>
              <tbody>{ctl.data.metrics.map((m: any) => <tr key={m.key} className={m.breach ? "t-bad" : ""}><td className="l">{m.label}{m.breach ? " ⚠" : ""}</td><td>{n0(m.this)}</td><td>{m.last === null ? "–" : n0(m.last)}</td><td>{m.variance_pct === null ? "–" : `${m.variance_pct > 0 ? "+" : ""}${m.variance_pct}%`}</td></tr>)}</tbody></table>
            <details><summary className="small-note">Top 20 changes by account</summary><table className="mini"><thead><tr><th className="l">Account</th><th className="l">Basis</th><th>m³</th><th>This bill</th><th>Last bill</th><th>Change</th></tr></thead>
              <tbody>{ctl.data.top_changes.map((r: any) => <tr key={r.acc_no}><td className="l"><Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link> {r.name}</td><td className="l small-note">{(r.basis ?? "").toLowerCase()}</td><td>{n0(r.m3)}</td><td>{n0(r.total)}</td><td>{n0(r.last_total)}</td><td><b>{n0(r.change)}</b></td></tr>)}</tbody></table></details>
          </div>}
          {s.undecided > 0 && cyc.status !== "BILLED" && <div className="callout warn" style={{ marginBottom: 12 }}>
            {n0(s.undecided)} reading(s) are still waiting for a decision. They are drafted on average; <Link to="/cis/readings">decide them</Link> before approving if you can.</div>}
          {s.large_unread?.n > 0 && cyc.status !== "BILLED" && <div className="callout warn" style={{ marginBottom: 12 }}>
            {n0(s.large_unread.n)} large account(s) ({n0(s.large_unread.threshold)} m³ a month or more) have no accepted reading and are drafted on average for {kes(s.large_unread.total)}. Get actual readings for them before approving — filter the drafts by "Not read: on average".</div>}
          {!t.n ? <div className="card">No draft yet. Compute the draft bills once the readings are in.</div> : (
            <>
              <div className="grid g5" style={{ marginBottom: 14 }}>
                <Stat label="Bills" value={n0(t.billed)} hint={`${n0(t.n)} active accounts · ${n0(t.n - t.billed)} with nothing to bill`} />
                <Stat label="Volume billed" value={`${n0(t.m3)} m³`} hint={s.previous?.m3 ? `${month(s.previous.period)}: ${n0(s.previous.m3)} m³` : undefined} />
                <Stat label="Water" value={kes(t.water)} hint={`levy ${kes(t.levy)}`} />
                <Stat label="Sewer" value={kes(t.sewer)} hint={t.rent ? `meter rent ${kes(t.rent)}` : undefined} />
                <Stat label="Total to invoice" value={kes(t.total)} tone={chg !== null && Math.abs(chg) > 0.1 ? "warn" : undefined}
                  hint={chg !== null ? `${chg > 0 ? "+" : ""}${(chg * 100).toFixed(1)}% vs ${month(s.previous.period)} (${s.previous.src})` : undefined} />
              </div>
              <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)", gap: 14 }}>
                <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>By basis</b></div><table>
                  <thead><tr><th className="l">Basis</th><th>Bills</th><th>m³</th><th>Amount</th></tr></thead>
                  <tbody>{s.by_basis.map((b: any) => <tr key={b.basis} className={`clickable ${basis === b.basis ? "selected" : ""}`} onClick={() => setBasis(basis === b.basis ? "" : b.basis)}>
                    <td className="l">{BASIS[b.basis] ?? b.basis}</td><td>{n0(b.n)}</td><td>{n0(b.m3)}</td><td>{n0(b.total)}</td></tr>)}</tbody></table></div>
                <div className="card" style={{ padding: 0 }}><div className="drill-bar"><b>By category</b></div><div className="tbl-wrap"><table>
                  <thead><tr><th className="l">Category</th><th>Bills</th><th>m³</th><th>Water</th><th>Sewer</th><th>Total</th></tr></thead>
                  <tbody>{s.by_category.map((b: any) => <tr key={b.k}><td className="l">{b.k}</td><td>{n0(b.n)}</td><td>{n0(b.m3)}</td><td>{n0(b.water)}</td><td>{n0(b.sewer)}</td><td>{n0(b.total)}</td></tr>)}</tbody></table></div></div>
              </div>
              <div className="seg" style={{ margin: "4px 0 10px" }}>{[["drafts", "Draft bills"], ["estimated", "Estimated billing"]].map(([k, l]) => <button key={k} className={view === k ? "on" : ""} onClick={() => setView(k)}>{l}</button>)}</div>
              {view === "estimated" ? <EstimatedBilling period={period} /> :
              <div className="card" style={{ padding: 0 }}>
                <div className="drill-bar"><b>Draft bills {basis && `· ${BASIS[basis] ?? basis}`}</b><span className="spacer" />
                  <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account or name" style={{ width: 200 }} />
                  {basis && <button className="ghost small" onClick={() => setBasis("")}>Clear filter</button>}</div>
                <div className="tbl-wrap"><table>
                  <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Category</th><th className="l">Basis</th><th>m³</th><th>Water</th><th>Sewer</th><th>Levy</th><th>Rent</th><th>Total</th><th className="l">Rule applied</th></tr></thead>
                  <tbody>{!rows.data ? <tr><td colSpan={11}><Loading /></td></tr> : rows.data.map((r) => (
                    <tr key={r.acc_no}><td className="l mono"><Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link></td><td className="l">{r.name}</td><td className="l small-note">{r.category}</td>
                      <td className="l small-note">{(r.basis ?? "").replace(/_/g, " ").toLowerCase()}</td><td>{n2(r.m3)}</td><td>{n0(r.water)}</td><td>{n0(r.sewer)}</td><td>{n0(r.levy)}</td><td>{n0(r.meter_rent)}</td><td><b>{n0(r.total)}</b></td>
                      <td className="l small-note">{(r.note ?? "").replace(/_/g, " ").toLowerCase()}</td></tr>))}</tbody></table></div>
                {(rows.data?.length ?? 0) >= 500 && <div className="small-note" style={{ padding: 10 }}>Largest 500 shown — filter by basis or search.</div>}
              </div>}
            </>
          )}
          <div className="card"><b>Trail</b>
            <ul className="trail">{(trail.data ?? []).map((x: any) => <li key={x.id}><b>{x.action.toLowerCase()}</b> by {x.by_user} · {dateTime(x.at)} {x.detail ? <span className="muted">{JSON.stringify(x.detail)}</span> : null}</li>)}</ul>
            {cyc?.status === "BILLED" && <Link to={`/cis/invoices?period=${period}`}><button className="ghost">View the invoices →</button></Link>}
          </div>
        </>
      )}
    </>
  );
}
