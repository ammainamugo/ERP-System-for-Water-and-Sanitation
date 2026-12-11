import { useState } from "react";
import { post } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0, n2 } from "../format";
import { useNotify } from "../notify";

/** v4.12: each check / master meter against the sum of its sub-meters this month; link sub-meters from suggestions. */
export default function CheckMeters({ period }: { period: string }) {
  const notify = useNotify();
  const d = useApi<any>(period ? `/cis/readings/check-meters?period=${period}` : null, [period]);
  const [open, setOpen] = useState<string | null>(null);
  if (d.error) return <ErrorBox error={d.error} />;
  if (!d.data) return <Loading />;
  return (
    <>
      <div className="card" style={{ padding: 0 }}>
        <div className="drill-bar"><b>Check meters vs sub-meters</b><span className="spacer" />
          <span className="muted">tolerance ±{d.data.tolerance_pct}% · {d.data.breaches} beyond it · {d.data.unmapped} without sub-meters</span></div>
        <div className="tbl-wrap"><table>
          <thead><tr><th className="l">Check meter</th><th className="l">Zone / route</th><th>Its m³</th><th>Sub-meters</th><th>Their m³</th><th>Difference</th><th>Variance</th><th></th></tr></thead>
          <tbody>{d.data.rows.map((r: any) => <tr key={r.acc_no} className={r.breach ? "row-bad" : undefined}>
            <td className="l"><b>{r.acc_no}</b> {r.name}<div className="small-note">{r.meter_role.toLowerCase()} · meter {r.meter_no ?? "–"}</div></td>
            <td className="l">{r.zone} / {r.route}</td>
            <td>{r.m3 == null ? "–" : n2(r.m3)}</td>
            <td>{n0(r.sub_count)}{r.sub_missing ? <div className="small-note">{r.sub_missing} not read</div> : null}</td>
            <td>{r.sub_m3 == null ? "–" : n2(r.sub_m3)}</td>
            <td>{r.difference_m3 == null ? "–" : n2(r.difference_m3)}</td>
            <td>{r.variance_pct == null ? "–" : <span className={`badge ${r.breach ? "bad" : "ok"}`}>{r.variance_pct}%</span>}</td>
            <td><button className="ghost small" onClick={() => setOpen(open === r.acc_no ? null : r.acc_no)}>{r.sub_count ? "Sub-meters" : "Map sub-meters"}</button></td>
          </tr>)}</tbody></table></div>
      </div>
      {open && <Mapping acc={open} linked={d.data.rows.find((r: any) => r.acc_no === open)?.subs ?? []}
        onDone={() => { d.reload(); notify({ tone: "success", title: "Sub-meters saved" }); }} />}
    </>
  );
}

function Mapping({ acc, linked, onDone }: { acc: string; linked: any[]; onDone: () => void }) {
  const notify = useNotify();
  const s = useApi<any>(`/cis/readings/check-meters/${acc}/suggest`, [acc]);
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async (body: any) => {
    setBusy(true);
    try { await post(`/cis/readings/check-meters/${acc}/link`, body); s.reload(); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    finally { setBusy(false); }
  };
  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>Sub-meters of {acc}</h3>
      {linked.length ? <table><tbody>{linked.map((x: any) => <tr key={x.acc_no}><td className="l">{x.acc_no}</td><td className="l">{x.name}</td>
        <td>{x.m3 == null ? "–" : `${n2(x.m3)} m³`}</td><td><button className="ghost small" disabled={busy} onClick={() => send({ remove: [x.acc_no] })}>Remove</button></td></tr>)}</tbody></table>
        : <p className="muted">None linked yet.</p>}
      <div style={{ display: "flex", gap: 8, alignItems: "end", margin: "10px 0" }}>
        <label className="f" style={{ flex: 1 }}>Add accounts (comma or space separated)<input value={extra} onChange={(e) => setExtra(e.target.value)} placeholder="10403350 10403351" /></label>
        <button disabled={busy || !extra.trim()} onClick={() => { send({ add: extra.split(/[\s,;]+/).filter(Boolean) }); setExtra(""); }}>Add</button>
      </div>
      <h4>Suggestions (same plot, name, route)</h4>
      {!s.data ? <Loading /> : !s.data.suggestions.length ? <p className="muted">No suggestions: add the accounts by number.</p> :
        <div className="tbl-wrap" style={{ maxHeight: 340 }}><table><thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Plot</th><th className="l">Why</th><th></th></tr></thead>
          <tbody>{s.data.suggestions.map((x: any) => <tr key={x.acc_no}><td className="l">{x.acc_no}</td><td className="l">{x.name}</td><td className="l">{x.plot_no ?? ""}</td>
            <td className="l small-note">{x.why}{x.parent_acc && !x.linked ? ` · now under ${x.parent_acc}` : ""}</td>
            <td>{x.linked ? <span className="badge ok">linked</span> : <button className="ghost small" disabled={busy} onClick={() => send({ add: [x.acc_no] })}>Link</button>}</td></tr>)}</tbody></table></div>}
    </div>
  );
}
