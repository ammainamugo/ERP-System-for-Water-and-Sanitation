import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { del, download, get, post, put } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { kes, n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { ImportButton, MONTHS, useBy } from "./common";
import { CeilingBar, pctChange, StatusChip, useLineIndex } from "./Prep";

const EMPTY = { line_code: "", description: "", site: "", unit: "", qty: "1", unit_cost: "", times: "1", phasing: "even", phase_month: "",
  priority: "", funding: "", impact: "", justification: "", procurement: false };
const ACTION_LABEL: Record<string, string> = { submit: "Submit to Finance", review: "Mark as reviewed", approve: "Approve",
  return: "Return to department", reopen: "Re-open" };
const NEXT: Record<string, string[]> = { DRAFT: ["submit"], RETURNED: ["submit"], SUBMITTED: ["review", "return"],
  REVIEWED: ["approve", "return"], APPROVED: ["reopen", "return"] };

/** One department's budget for the cycle: its lines with last year's actual, this year's budget and projection,
 *  the costed items behind each line, Finance's recommendations, and the approval steps. */
export default function PrepDept() {
  const { cid, dept } = useParams();
  const notify = useNotify();
  const [by, setBy] = useBy();
  const d = useApi<any>(`/perf/prep/cycles/${cid}/dept/${dept}`, [cid, dept]);
  const [edit, setEdit] = useState<{ id?: number; f: any } | null>(null);
  const [line, setLine] = useState<string>("");
  const [acting, setActing] = useState<string | null>(null);
  const [comment, setComment] = useState("");
  const [fin, setFin] = useState<Record<number, string>>({});
  const [replace, setReplace] = useState(false);
  const x = d.data;
  const idx = useLineIndex(x?.chart ?? []);
  const items: any[] = useMemo(() => (x?.items ?? []).filter((i: any) => !line || i.line_code === line), [x, line]);
  if (!x) return d.error ? <ErrorBox error={d.error} /> : <Loading />;

  const kindOf = (code: string) => idx[code]?.line_type;
  const sum = (k: string, f: (i: any) => number) => x.items.filter((i: any) => kindOf(i.line_code) === k).reduce((a: number, i: any) => a + f(i), 0);
  const rec = (i: any) => (i.finance_amount ?? i.amount);
  const amount = (f: any) => {
    if (f.phasing === "custom") return null;
    const q = Number(f.qty || 0), u = Number(String(f.unit_cost || 0).replace(/,/g, "")), t = Number(f.times || 1);
    return q * u * t;
  };
  const saveItem = async () => {
    if (!edit) return;
    try {
      const body = { ...edit.f, by };
      if (edit.id) await put(`/perf/prep/cycles/${cid}/dept/${dept}/items/${edit.id}`, body);
      else await post(`/perf/prep/cycles/${cid}/dept/${dept}/items`, body);
      notify({ tone: "success", title: edit.id ? "Item updated" : "Item added" });
      setEdit(null); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const removeItem = async (i: any) => {
    if (!confirm(`Remove “${i.description}”?`)) return;
    try { await del(`/perf/prep/cycles/${cid}/dept/${dept}/items/${i.id}?by=${encodeURIComponent(by)}`); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not removed", text: e.message }); }
  };
  const saveFinance = async () => {
    try {
      for (const [id, v] of Object.entries(fin)) {
        await put(`/perf/prep/cycles/${cid}/dept/${dept}/items/${id}/finance`, { amount: v.trim() === "" ? null : Number(v.replace(/,/g, "")), by });
      }
      notify({ tone: "success", title: `${Object.keys(fin).length} recommendation(s) saved` });
      setFin({}); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const doAction = async () => {
    if (!acting) return;
    try {
      const r: any = await post(`/perf/prep/cycles/${cid}/dept/${dept}/action`, { action: acting, comment, by });
      notify({ tone: "success", title: `${x.dept_name}: ${r.status.toLowerCase()}` });
      setActing(null); setComment(""); d.reload();
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const suggest = async () => {
    if (!edit?.f.line_code) return;
    try {
      const s: any = await get(`/perf/prep/cycles/${cid}/dept/${dept}/suggest/${edit.f.line_code}`);
      setEdit({ ...edit, f: { ...edit.f, qty: "1", times: "1", unit_cost: String(s.amount), phasing: s.phasing, unit: "year",
        description: edit.f.description || `${idx[edit.f.line_code]?.name} - FY ${x.fy_label}`,
        justification: edit.f.justification || `This year's ${s.basis_kind} ${n0(s.basis)} plus ${(s.growth * 100).toFixed(1)}% (revenue growth and tariff change).` } });
    } catch (e: any) { notify({ tone: "error", title: "No suggestion", text: e.message }); }
  };
  const prefill = async () => {
    try { const r: any = await post(`/perf/prep/cycles/${cid}/dept/${dept}/prefill-income`, { by }); notify({ tone: "success", title: `${r.added} income line(s) started`, text: "Check each figure and change it where needed." }); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
  };
  const s = x.submission;
  const opex = sum("EXPENSE", rec), capex = sum("CAPEX", rec), income = sum("INCOME", rec);
  return (
    <>
      <PageHeader title={`${x.dept_name} · budget FY ${x.fy_label}`}
        sub={<><Link to={`/budget/prep?cycle=${cid}`}>‹ {x.cycle.name}</Link> · <StatusChip s={s.status} />
          {s.updated_by && <span className="muted"> · last change by {s.updated_by}</span>}</>}
        actions={<div className="row-actions">
          {(NEXT[s.status] ?? []).map((a) => (
            <button key={a} className={a === "return" || a === "reopen" ? "secondary" : ""} onClick={() => { setActing(a); setComment(""); }}
              disabled={x.cycle.status !== "OPEN"}>
              {a === "submit" && <Icon name="send" size={15} />} {ACTION_LABEL[a]}</button>))}
        </div>} />
      {x.cycle.guidelines && <div className="info"><b>Guidelines: </b>{x.cycle.guidelines}</div>}
      {s.status === "RETURNED" && x.actions[0]?.comment && <div className="err" style={{ background: "#fff7ed", color: "#9a3412" }}>
        <b>Returned by {x.actions[0].acted_by}:</b> {x.actions[0].comment}</div>}
      <div className="grid g4" style={{ marginBottom: 14 }}>
        <Stat label="Operating costs" value={kes(opex)} hint={<CeilingBar used={opex} ceiling={x.ceiling.OPEX} />} tone={x.ceiling.OPEX && opex > x.ceiling.OPEX ? "bad" : undefined} />
        <Stat label="Capital (CAPEX)" value={kes(capex)} hint={<CeilingBar used={capex} ceiling={x.ceiling.CAPEX} />} tone={x.ceiling.CAPEX && capex > x.ceiling.CAPEX ? "bad" : undefined} />
        <Stat label="Income" value={income ? kes(income) : "–"} hint="water, sewer and other sales" />
        <Stat label="Items" value={n0(x.items.length)} hint={x.finance_editable || s.status === "APPROVED" ? "amounts at Finance's recommendation" : "amounts as asked"} />
      </div>

      <div className="card" style={{ padding: 0, marginBottom: 14 }}>
        <div className="ag-bar"><h2 style={{ margin: 0 }}>Budget lines</h2>
          <span className="muted small-note">Click a line to see and add its items. Last year and this year come from the budget and the actuals loaded so far.</span></div>
        <div className="tbl-wrap">
          <table>
            <thead><tr><th className="l">Line</th><th>Last year actual</th><th>This year budget</th><th>This year actual to date</th><th>Projected full year</th>
              <th>Proposed</th><th>Change on this year</th><th>Finance recommends</th><th>Items</th></tr></thead>
            <tbody>
              {x.lines.map((l: any) => (
                <tr key={l.code} className={`clickable ${line === l.code ? "sel-row" : ""}`} onClick={() => setLine(line === l.code ? "" : l.code)}>
                  <td className="l"><span className="code">{l.code}</span>{l.name} <span className="muted small-note">{l.line_type === "CAPEX" ? "capital" : l.line_type === "INCOME" ? "income" : ""}</span></td>
                  <td className="muted">{n0(l.prev_actual)}</td><td>{n0(l.cur_budget)}</td>
                  <td className="muted">{l.cur_ytd !== null && l.cur_ytd !== undefined ? <>{n0(l.cur_ytd)} <span className="small-note">({l.months_elapsed} mo)</span></> : "–"}</td>
                  <td className="muted">{n0(l.cur_projection)}</td>
                  <td className="strong">{l.proposed ? n0(l.proposed) : "–"}</td>
                  <td>{l.proposed ? pctChange(l.proposed, l.cur_budget) : "–"}</td>
                  <td>{l.items ? n0(l.recommended) : "–"}</td>
                  <td>{l.items || ""}</td>
                </tr>))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card" style={{ padding: 0 }}>
        <div className="ag-bar">
          <div className="ag-group"><h2 style={{ margin: 0 }}>Items{line && <> · {idx[line]?.name} <button className="ghost small" onClick={() => setLine("")}><Icon name="x" size={13} /> all lines</button></>}</h2></div>
          <div className="ag-group">
            <button className="secondary" onClick={() => download(`/perf/prep/cycles/${cid}/dept/${dept}/template`)}><Icon name="download" size={15} /> Excel template</button>
            {x.editable && <>
              <label className="chk"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> replace all items</label>
              <ImportButton label="Import" path={`/perf/prep/cycles/${cid}/dept/${dept}/import`} fields={{ replace: replace ? "true" : undefined }} onDone={d.reload} />
              {x.lines.some((l: any) => l.line_type === "INCOME" && l.dept === dept && !l.items) &&
                <button className="secondary" onClick={prefill} title="One item per income line without items: this year's projection plus the growth and tariff assumptions">Start income lines from this year</button>}
              <button onClick={() => setEdit({ f: { ...EMPTY, line_code: line || x.lines.find((l: any) => l.dept === dept)?.code || "" } })}><Icon name="plus" size={15} /> Add item</button>
            </>}
          </div>
        </div>
        {!x.editable && !x.finance_editable && <div className="locked-note" style={{ margin: 12 }}><Icon name="lock" size={14} />
          The submission is {s.status.toLowerCase()}; items can be changed after it is returned to the department.</div>}
        {edit && <ItemForm x={x} f={edit.f} setF={(f: any) => setEdit({ ...edit, f })} amount={amount(edit.f)} onSave={saveItem} onCancel={() => setEdit(null)}
          suggest={idx[edit.f.line_code]?.line_type === "INCOME" ? suggest : undefined} isNew={!edit.id} />}
        <div className="tbl-wrap">
          <table>
            <thead><tr><th className="l">Line</th><th className="l">Item</th><th className="l">Site</th><th>Qty</th><th>Unit cost</th><th>× a year</th>
              <th>Amount</th><th className="l">Spread</th><th className="l">Priority</th><th>Finance recommends</th><th /></tr></thead>
            <tbody>
              {items.map((i: any) => (
                <tr key={i.id}>
                  <td className="l"><span className="code">{i.line_code}</span></td>
                  <td className="l wrap"><b>{i.description}</b>{i.justification && <div className="muted small-note">{i.justification}</div>}
                    {i.finance_note && <div className="small-note warn-text">Finance: {i.finance_note}</div>}</td>
                  <td className="l">{i.site ?? ""}</td>
                  <td>{n0(i.qty)} <span className="muted small-note">{i.unit ?? ""}</span></td>
                  <td>{n0(i.unit_cost)}</td><td>{i.times}</td>
                  <td className="strong locked-num" title="Quantity × unit cost × times a year">{n0(i.amount)}</td>
                  <td className="l small-note">{x.phasings[i.phasing]}{i.phasing === "once" && i.phase_month !== null ? `: ${MONTHS[i.phase_month]}` : ""}</td>
                  <td className="l">{i.priority && <span className={`prio p-${i.priority}`}>{i.priority.toLowerCase()}</span>}{i.procurement && <span className="dchip">procurement</span>}</td>
                  <td>{x.finance_editable
                    ? <input className={`num-in ${fin[i.id] !== undefined ? "changed" : ""}`} value={fin[i.id] ?? (i.finance_amount !== null ? String(i.finance_amount) : "")}
                        placeholder={n0(i.amount)} onChange={(e) => setFin({ ...fin, [i.id]: e.target.value })} />
                    : i.finance_amount !== null ? <b>{n0(i.finance_amount)}</b> : <span className="muted">as asked</span>}</td>
                  <td className="nowrap">{x.editable && <>
                    <button className="ghost small" title="Change" onClick={() => setEdit({ id: i.id, f: { ...i, qty: String(i.qty), unit_cost: String(i.unit_cost), times: String(i.times),
                      phase_month: i.phase_month ?? "", site: i.site ?? "", unit: i.unit ?? "", priority: i.priority ?? "", funding: i.funding ?? "", impact: i.impact ?? "", justification: i.justification ?? "" } })}><Icon name="edit" size={14} /></button>
                    <button className="ghost small" title="Remove" onClick={() => removeItem(i)}><Icon name="x" size={14} /></button></>}</td>
                </tr>))}
              {!items.length && <tr><td colSpan={11} className="l muted">No items{line ? " on this line" : ""} yet.{x.editable ? " Add them one by one or fill in the Excel template and import it." : ""}</td></tr>}
              {items.length > 0 && <tr className="total"><td className="l" colSpan={6}>Total{line ? " of this line" : ""}</td>
                <td>{n0(items.reduce((a, i) => a + i.amount, 0))}</td><td colSpan={2} /><td>{n0(items.reduce((a, i) => a + rec(i), 0))}</td><td /></tr>}
            </tbody>
          </table>
        </div>
        {x.finance_editable && <div className="save-bar" style={{ margin: 0, borderRadius: 0 }}>
          <span>Finance: type a recommended amount where it should differ from what the department asks (empty = as asked).</span>
          <span style={{ flex: 1 }} />
          <input value={by} onChange={(e) => setBy(e.target.value)} placeholder="Your name" style={{ width: 150 }} />
          <button onClick={saveFinance} disabled={!Object.keys(fin).length}>Save recommendations</button>
        </div>}
      </div>

      {x.actions.length > 0 && <div className="card">
        <h2>History</h2>
        <table><tbody>{x.actions.map((a: any) => (
          <tr key={a.id}><td className="l nowrap">{new Date(a.acted_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
            <td className="l"><b>{ACTION_LABEL[a.action] ?? a.action}</b> by {a.acted_by}</td>
            <td className="l wrap">{a.comment}</td></tr>))}</tbody></table>
      </div>}

      {acting && <div className="modal-back" onClick={() => setActing(null)}>
        <div className="modal" style={{ width: "min(520px, 100%)" }} onClick={(e) => e.stopPropagation()}>
          <h2>{ACTION_LABEL[acting]} · {x.dept_name}</h2>
          <p className="muted">{acting === "submit" ? `Sends ${x.items.length} item(s), ${kes(x.items.reduce((a: number, i: any) => a + i.amount, 0))}, to Finance. Items cannot be changed until it is returned.`
            : acting === "return" ? "The department can change its items again. Say what needs to change." : acting === "approve" ? "Approved submissions are included in the company budget."
            : acting === "review" ? "Finance's recommended amounts go forward for approval." : "Takes the submission back to Finance review."}</p>
          <label className="f">Comment{acting === "return" ? " (required)" : ""}<textarea rows={3} value={comment} onChange={(e) => setComment(e.target.value)} /></label>
          <label className="f" style={{ marginTop: 8 }}>Your name<input value={by} onChange={(e) => setBy(e.target.value)} /></label>
          <div className="actions"><button className="ghost" onClick={() => setActing(null)}>Cancel</button><button onClick={doAction}>{ACTION_LABEL[acting]}</button></div>
        </div>
      </div>}
    </>
  );
}

function ItemForm({ x, f, setF, amount, onSave, onCancel, suggest, isNew }: {
  x: any; f: any; setF: (f: any) => void; amount: number | null; onSave: () => void; onCancel: () => void; suggest?: () => void; isNew: boolean;
}) {
  const own = x.chart.filter((c: any) => c.dept === x.dept);
  const other = x.chart.filter((c: any) => c.dept !== x.dept);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  return (
    <div className="item-form">
      <div className="grid g4">
        <label className="f" style={{ gridColumn: "span 2" }}>Budget line
          <select value={f.line_code} onChange={set("line_code")}>
            <option value="">Choose…</option>
            <optgroup label={`${x.dept_name} lines`}>{own.map((c: any) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}</optgroup>
            <optgroup label="Other lines">{other.map((c: any) => <option key={c.code} value={c.code}>{c.code} · {c.name}</option>)}</optgroup>
          </select></label>
        <label className="f" style={{ gridColumn: "span 2" }}>Description<input value={f.description} onChange={set("description")} placeholder="e.g. 200 mm bulk meter for upper Kayole DMA" /></label>
        <label className="f">Site / location<input value={f.site} onChange={set("site")} /></label>
        <label className="f">Unit<input value={f.unit} onChange={set("unit")} placeholder="No, m, litres…" /></label>
        <label className="f">Quantity<input className="num" value={f.qty} onChange={set("qty")} /></label>
        <label className="f">Unit cost (KES)<input className="num" value={f.unit_cost} onChange={set("unit_cost")} /></label>
        <label className="f">Times a year<select value={f.times} onChange={set("times")}>
          {["1", "2", "4", "6", "12"].map((t) => <option key={t} value={t}>{t === "1" ? "once (1)" : t === "12" ? "monthly (12)" : t === "4" ? "quarterly (4)" : t}</option>)}
        </select></label>
        <label className="f">Spread over the year<select value={f.phasing} onChange={set("phasing")}>
          {Object.entries(x.phasings).filter(([k]) => k !== "custom").map(([k, l]: any) => <option key={k} value={k}>{l}</option>)}
        </select></label>
        {f.phasing === "once" ? <label className="f">Month<select value={f.phase_month} onChange={set("phase_month")}>
          <option value="">Choose…</option>{MONTHS.map((m, i) => <option key={m} value={i}>{m}</option>)}</select></label> : <div />}
        <div className="f"><span>Amount (worked out)</span><div className="lock-pill big">KES {n0(amount)}</div></div>
        <label className="f">Priority<select value={f.priority} onChange={set("priority")}><option value="">–</option>{["HIGH", "MEDIUM", "LOW"].map((p) => <option key={p}>{p}</option>)}</select></label>
        <label className="f">Funding source<input value={f.funding} onChange={set("funding")} placeholder="internal, grant…" /></label>
        <label className="f" style={{ gridColumn: "span 2" }}>Impact / target<input value={f.impact} onChange={set("impact")} placeholder="e.g. reduce NRW in upper Kayole from 40% to 20%" /></label>
        <label className="f" style={{ gridColumn: "span 2" }}>Justification<input value={f.justification} onChange={set("justification")} /></label>
        <label className="chk" style={{ alignSelf: "end" }}><input type="checkbox" checked={!!f.procurement} onChange={set("procurement")} /> Goes through procurement</label>
      </div>
      <div className="actions">
        {suggest && <button className="secondary" onClick={suggest} title="This year's projection plus the revenue growth and tariff assumptions">Suggest from this year</button>}
        <span className="spacer" />
        <button className="ghost" onClick={onCancel}>Cancel</button>
        <button onClick={onSave} disabled={!f.line_code || !f.description}>{isNew ? "Add item" : "Save item"}</button>
      </div>
    </div>
  );
}
