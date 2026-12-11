import { Fragment, useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, put, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { compact, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { ImportButton, MONTHS, PeriodBar, usePeriod } from "./common";
import { allKeys, Ctx, DrillModal, ExpandAll, Fig, indexTree, key, SNode, TreeRows, useDrill, useExpand } from "./StmtDrill";

export default function Statements() {
  const p = usePeriod();
  const [tab, setTab] = useState("is");
  const q = qs({ fy: p.fy, version: p.version });
  const d = useApi<any>(p.fy ? `/perf/statements?${q}` : null, [q]);
  const s = d.data;
  const i = p.meta ? Math.max(0, p.meta.months.indexOf(p.month)) : 0;
  const ctx: Ctx = { fy: p.fy!, version: p.version, months: s?.months ?? [] };

  return (
    <>
      <PageHeader title="Financial statements"
        sub={<>Income statement, balance sheet and cash flow from the budget in force, against actuals. The balance sheet starts from
          the opening balances and moves each month with billing, collections, payments, capital expenditure, depreciation,
          provisions and loan repayments.</>}
        actions={<button onClick={() => download(`/perf/statements/export?${q}`)}><Icon name="download" size={15} /> Export Excel</button>} />
      <PeriodBar p={p} withVersion monthLabel="Balance sheet at" />
      <Tabs tabs={[["is", "Income statement"], ["bs", "Balance sheet"], ["cf", "Cash flow"], ["coll", "Collections & receivables"], ["open", "Opening balances"]]}
        value={tab} onChange={setTab} />
      <ErrorBox error={d.error} />
      {tab === "open" ? <Opening fy={p.fy!} onSaved={d.reload} /> : !s ? <Loading /> : (
        <>
          {tab === "is" && <IncomeStatement s={s} ctx={ctx} />}
          {tab === "bs" && <BalanceSheet s={s} i={i} ctx={ctx} />}
          {tab === "cf" && <CashFlow s={s} ctx={ctx} />}
          {tab === "coll" && <Collections s={s} ctx={ctx} />}
        </>
      )}
    </>
  );
}

function IncomeStatement({ s, ctx }: { s: any; ctx: Ctx }) {
  const n = s.actual.income.length;
  const exp = useExpand();
  const dr = useDrill();
  const chart = s.months.map((_: any, j: number) => ({ m: MONTHS[j], budget: s.budget.net[j], actual: j < n ? s.actual.net[j] : null }));
  const sum = (a: any[], k = 12) => a.slice(0, k).reduce((x, y) => x + (y ?? 0), 0);
  const B: SNode[] = s.budget.trees.is.slice(0, 3), A: SNode[] = s.actual.trees.is.slice(0, 3);
  const cells = (kind: "budget" | "actual") => (nd: SNode, depth: number) => (
    <>
      {MONTHS.map((_, j) => <td key={j} className={kind === "actual" ? "act" : ""}>
        {kind === "actual" && j >= n ? "" : <Fig v={nd.values[j]} onOpen={() => dr.show(nd, kind, j)} />}</td>)}
      <td className={depth ? "" : "b"}>{kind === "budget" ? n0(sum(nd.values)) : ""}</td>
      <td className={kind === "actual" && !depth ? "b" : ""}>{n0(sum(nd.values, n))}</td>
    </>);
  const keys = [...allKeys(B, " - budget"), ...allKeys(A, " - actual")];
  return (
    <>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><span className="muted small-note">Click ▸ to expand a row into its groups and budget lines; click any figure to see what makes it up, down to the original records.</span>
          <span className="spacer" /><ExpandAll exp={exp} keys={keys} /></div>
        <div className="tbl-wrap"><table className="stmt">
          <thead><tr><th className="l"></th>{MONTHS.map((m) => <th key={m}>{m}</th>)}<th>Year</th><th>To date</th></tr></thead>
          <tbody>
            {B.map((bn, j) => (
              <Fragment key={bn.id}>
                <TreeRows nodes={[bn]} exp={exp} labelSuffix=" - budget" cells={cells("budget")} rowClass={(_, d) => (!d && j === 2 ? "mr-total" : "")} />
                <TreeRows nodes={[A[j]]} exp={exp} labelSuffix=" - actual" cells={cells("actual")} rowClass={(_, d) => (!d && j === 2 ? "mr-total" : "")} />
              </Fragment>))}
          </tbody>
        </table></div>
      </div>
      <div className="card">
        <h2>Net result by month</h2>
        <div style={{ height: 240 }}>
          <ResponsiveContainer>
            <BarChart data={chart} margin={{ left: 8, right: 8 }}>
              <CartesianGrid stroke="#eef1f5" vertical={false} />
              <XAxis dataKey="m" tick={{ fontSize: 12 }} />
              <YAxis tickFormatter={compact} tick={{ fontSize: 11 }} width={56} />
              <Tooltip formatter={(v: any) => n0(v)} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="budget" name="Budget" fill="#b9c6d8" isAnimationActive={false} />
              <Bar dataKey="actual" name="Actual" fill="#0f7b8a" isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>
      {dr.open && <DrillModal ctx={ctx} start={dr.open} onClose={dr.close} />}
    </>
  );
}

function BalanceSheet({ s, i, ctx }: { s: any; i: number; ctx: Ctx }) {
  const exp = useExpand();
  const dr = useDrill();
  const ai = Math.min(i, s.actual.bs.length - 1);
  const B: SNode[] = s.budget.trees.bs;
  const AI = useMemo(() => indexTree(s.actual.trees.bs), [s]);
  const opening = (nd: SNode, depth: number) => (/:open/.test(nd.id) ? nd.values[0] : depth === 0 ? nd.children?.[0]?.values[0] ?? 0 : 0);
  const cells = (bn: SNode, depth: number) => {
    const an = AI[key(bn)];
    const av = ai >= 0 && an ? an.values[ai] : null;
    const bv = bn.values[i];
    return (
      <>
        <td>{n0(opening(bn, depth))}</td>
        <td><Fig full v={bv} onOpen={() => dr.show(bn, "budget", i, true)} /></td>
        <td className="act">{av === null ? "–" : <Fig full v={av} onOpen={() => an && dr.show(an, "actual", ai, true)} />}</td>
        <td>{av !== null && ai === i ? n0((av ?? 0) - (bv ?? 0)) : "–"}</td>
        <td><Fig full v={bn.values[11]} onOpen={() => dr.show(bn, "budget", 11, true)} /></td>
      </>);
  };
  const side = (f: (x: string) => boolean) => B.filter((nd) => f(nd.note ?? ""));
  const tot = (nodes: SNode[], f: (nd: SNode) => number | null) => nodes.reduce((a, nd) => a + (f(nd) ?? 0), 0);
  const block = (title: string, nodes: SNode[]) => (
    <>
      <tr className="sec-row"><td className="l" colSpan={6}>{title}</td></tr>
      <TreeRows nodes={nodes} exp={exp} cells={cells} />
      <tr className="mr-total"><td className="l">Total</td><td>{n0(tot(nodes, (nd) => opening(nd, 0)))}</td><td>{n0(tot(nodes, (nd) => nd.values[i]))}</td>
        <td>{ai >= 0 ? n0(tot(nodes, (nd) => AI[key(nd)]?.values[ai] ?? 0)) : "–"}</td><td /><td>{n0(tot(nodes, (nd) => nd.values[11]))}</td></tr>
    </>
  );
  const assets = side((x) => x === "A"), le = side((x) => x !== "A");
  const diff = tot(assets, (nd) => opening(nd, 0)) - tot(le, (nd) => opening(nd, 0));
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="drill-bar"><span className="muted small-note">Each balance = the opening balance + the movements from July to the month. Expand a row, or click a figure, to see them.</span>
        <span className="spacer" /><ExpandAll exp={exp} keys={allKeys(B)} /></div>
      <div className="tbl-wrap"><table className="stmt">
        <thead><tr><th className="l"></th><th>Opening</th><th>Budget {MONTHS[i]}</th><th>Actual {MONTHS[ai] ?? ""}</th><th>Actual - budget</th><th>Budget 30 June</th></tr></thead>
        <tbody>
          {block("Assets", assets)}
          {block("Equity and liabilities", le)}
        </tbody>
      </table></div>
      {Math.abs(diff) > 1 && <div className="warn-note">The opening balances do not balance: {diff > 0 ? "assets exceed equity and liabilities" : "equity and liabilities exceed assets"} by {n0(Math.abs(diff))}.
        The difference is carried unchanged every month - correct the opening balances (tab Opening balances) to remove it.</div>}
      {s.settings?.opening_bs_note && <div className="muted small-note" style={{ padding: "0 12px 12px" }}>Opening balances: {s.settings.opening_bs_note}</div>}
      {ai < i && <div className="muted small-note" style={{ padding: "0 12px 12px" }}>Actuals are available to {MONTHS[ai]} (the latest month with billing data).</div>}
      {dr.open && <DrillModal ctx={ctx} start={dr.open} onClose={dr.close} />}
    </div>
  );
}

function CashFlow({ s, ctx }: { s: any; ctx: Ctx }) {
  const exp = useExpand();
  const dr = useDrill();
  const table = (kind: "budget" | "actual", title: string) => {
    const src = s[kind];
    const nodes: SNode[] = src.trees.cf;
    const n = src.cf.length;
    return (
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>{title}</b><span className="spacer" /><ExpandAll exp={exp} keys={allKeys(nodes, `|${kind}`)} /></div>
        <div className="tbl-wrap"><table className="stmt">
          <thead><tr><th className="l"></th>{MONTHS.slice(0, n).map((m) => <th key={m}>{m}</th>)}<th>Year</th></tr></thead>
          <tbody>
            <TreeRows nodes={nodes} exp={exp} keySuffix={`|${kind}`}
              rowClass={(nd, d) => (!d && /:(op|net|close)$/.test(nd.id) ? "mr-total" : "")}
              cells={(nd) => (
                <>{nd.values.slice(0, n).map((v, j) => <td key={j}><Fig v={v} onOpen={() => dr.show(nd, kind, j)} /></td>)}
                  <td className="b">{/:(open|close)$/.test(nd.id) ? "" : n0(nd.values.reduce((a: number, x) => a + (x ?? 0), 0))}</td></>)} />
          </tbody>
        </table></div>
      </div>
    );
  };
  return <>{table("budget", "Budget")}{s.actual.cf.length > 0 && table("actual", "Actual")}
    {dr.open && <DrillModal ctx={ctx} start={dr.open} onClose={dr.close} />}</>;
}

function Collections({ s, ctx }: { s: any; ctx: Ctx }) {
  const m = s.model;
  const dr = useDrill();
  const n = s.actual.collections.length;
  const target: SNode = { id: "t:target", label: "Collection target", values: m.collections_target, children: [
    { id: "t:cur", label: `${Math.round(m.current_rate * 100)}% of the previous month's billing`, values: m.collections_current_part },
    { id: "t:arr", label: `Arrears collected (${Math.round(m.arrears_rate * 100)}% of opening arrears ${m.arrears_basis === "annual" ? "a year" : "a month"})`, values: m.collections_arrears_part }] };
  const recv: SNode = { id: "t:recv", label: "Receivables target", values: m.receivables_target, children: [
    { id: "t:recv:arr", label: "Arrears (plan)", values: m.arrears_budget }, { id: "t:recv:bill", label: "Budgeted billing of the month", values: m.billing_budget }] };
  return (
    <div className="card" style={{ padding: 0 }}>
      <div className="mon-head">
        Collection target = {Math.round(m.current_rate * 100)}% of the previous month's billing ({s.settings.collection.billing_basis === "actual" ? "actual billing once known, budget before" : "budget billing"})
        + {Math.round(m.arrears_rate * 100)}% of the opening arrears {m.arrears_basis === "annual" ? "per year, spread evenly" : "outstanding, each month"}.
        The {Math.round((1 - m.current_rate) * 100)}% of billing not collected joins the arrears. Receivables = arrears + the month's bill (lower is better).
        Opening receivables {n0(m.opening_receivables)}; June billing {n0(m.opening_billing)}; opening arrears {n0(m.opening_arrears)}. Click a figure for what makes it up.
      </div>
      <div className="tbl-wrap"><table>
        <thead><tr><th className="l">Month</th><th>Billing budget</th><th>Billing actual</th><th>Collection target</th><th>Collections actual</th><th>of which current</th>
          <th>of which arrears</th><th>Arrears (plan)</th><th>Receivables target</th><th>Adjustment cap</th></tr></thead>
        <tbody>{s.months.map((mm: string, j: number) => (
          <tr key={mm}><td className="l">{MONTHS[j]} {mm.slice(0, 4)}</td>
            <td><Fig full v={m.billing_budget[j]} onOpen={() => dr.show(s.budget.trees.billing, "budget", j)} /></td>
            <td>{j < n ? <Fig full v={s.actual.trees.billing.values[j]} onOpen={() => dr.show(s.actual.trees.billing, "actual", j)} /> : n0(m.billing_actual[j])}</td>
            <td className="b"><Fig full v={m.collections_target[j]} onOpen={() => dr.show(target, "budget", j)} /></td>
            <td className="act">{j < n ? <Fig full v={s.actual.collections[j]} onOpen={() => dr.show(s.actual.trees.collections, "actual", j)} /> : "–"}</td>
            <td>{n0(m.collections_current_part[j])}</td><td>{n0(m.collections_arrears_part[j])}</td>
            <td>{n0(m.arrears_budget[j])}</td><td className="b"><Fig full v={m.receivables_target[j]} onOpen={() => dr.show(recv, "budget", j)} /></td>
            <td>{n0(m.adjustments_target[j])}</td></tr>))}</tbody>
      </table></div>
      {dr.open && <DrillModal ctx={ctx} start={dr.open} onClose={dr.close} />}
    </div>
  );
}

function Opening({ fy, onSaved }: { fy: number; onSaved: () => void }) {
  const notify = useNotify();
  const d = useApi<any>(`/perf/statements/opening?fy=${fy}`, [fy]);
  const [rows, setRows] = useState<any[]>([]);
  const [note, setNote] = useState("");
  useEffect(() => { if (d.data) { setRows(d.data.rows.map((r: any) => ({ ...r, amount: Number(r.amount) }))); setNote(d.data.note ?? ""); } }, [d.data]);
  const classes: [string, string, string][] = d.data?.classes ?? [];
  const sums = useMemo(() => {
    const a = rows.filter((r) => classes.find((c) => c[0] === r.grp)?.[2] === "A").reduce((x, r) => x + Number(r.amount || 0), 0);
    const le = rows.filter((r) => classes.find((c) => c[0] === r.grp)?.[2] !== "A").reduce((x, r) => x + Number(r.amount || 0), 0);
    return { a, le };
  }, [rows, classes]);
  const save = async () => {
    try { await put(`/perf/statements/opening?fy=${fy}`, { rows, note }); notify({ tone: "success", title: "Opening balances saved" }); d.reload(); onSaved(); }
    catch (e: any) { notify({ tone: "error", title: "Could not save", text: e.message }); }
  };
  if (!d.data) return <Loading />;
  return (
    <div className="card">
      <div className="row-actions" style={{ marginBottom: 10 }}>
        <div style={{ flex: 1 }} className="muted">Balances at 30 June {fy}. Assets {n0(sums.a)} · equity and liabilities {n0(sums.le)}
          {Math.abs(sums.a - sums.le) > 1 && <span className="warn-text"> · difference {n0(sums.a - sums.le)}</span>}</div>
        <button className="secondary" onClick={() => download(`/perf/statements/opening/template?fy=${fy}`)}><Icon name="download" size={15} /> Excel template</button>
        <ImportButton label="Import" path="/perf/statements/opening/import" fields={{ fy }} onDone={() => { d.reload(); onSaved(); }} />
        <button onClick={save}>Save</button>
      </div>
      <label className="f">Note<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <div className="tbl-wrap" style={{ marginTop: 10 }}><table>
        <thead><tr><th className="l">Class</th><th className="l">Item</th><th>Amount</th><th /></tr></thead>
        <tbody>
          {rows.map((r, j) => (
            <tr key={j}>
              <td className="l"><select value={r.grp} onChange={(e) => setRows(rows.map((x, k) => (k === j ? { ...x, grp: e.target.value } : x)))}>
                {classes.map(([c, lab]) => <option key={c} value={c}>{lab}</option>)}</select></td>
              <td className="l"><input value={r.name} onChange={(e) => setRows(rows.map((x, k) => (k === j ? { ...x, name: e.target.value } : x)))} style={{ width: 280 }} /></td>
              <td><input value={r.amount} onChange={(e) => setRows(rows.map((x, k) => (k === j ? { ...x, amount: e.target.value } : x)))} style={{ width: 150, textAlign: "right" }} /></td>
              <td><button className="ghost danger small" onClick={() => setRows(rows.filter((_, k) => k !== j))}>Remove</button></td>
            </tr>))}
        </tbody>
      </table></div>
      <button className="secondary" style={{ marginTop: 10 }} onClick={() => setRows([...rows, { grp: "OCA", name: "", amount: 0 }])}><Icon name="plus" size={15} /> Add item</button>
    </div>
  );
}
