import { useEffect, useState } from "react";
import { put } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0 } from "../format";

export function WasrebMapping() {
  const m = useApi<any>("/settings/wasreb");
  const [rules, setRules] = useState<{ prefix: string; line: string }[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (m.data) setRules(m.data.rules.map((r: any) => ({ ...r }))); }, [m.data]);
  if (!m.data) return <div className="card"><Loading /></div>;
  const lines: string[] = m.data.lines;
  const save = async () => {
    setErr(null);
    try { await put("/settings/wasreb", rules); setMsg("Saved. WARIS reports use the new mapping straight away."); m.reload(); }
    catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="grid g2">
      <div className="card">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <h2 style={{ flex: 1, margin: 0 }}>WASREB mapping rules</h2>
          <button className="secondary" onClick={() => setRules([...rules, { prefix: "", line: "Others" }])}>Add rule</button>
          <button onClick={save}>Save rules</button>
        </div>
        <div className="muted" style={{ margin: "8px 0 10px" }}>
          A bill type goes to the line of the longest rule it starts with (case and spacing ignored); anything else is "Others".
        </div>
        {msg && <div className="info">{msg}</div>}
        <ErrorBox error={err} />
        <table>
          <thead><tr><th className="l">Bill type starts with</th><th className="l">WASREB line</th><th></th></tr></thead>
          <tbody>
            {rules.map((r, i) => (
              <tr key={i}>
                <td className="l"><input type="text" value={r.prefix} onChange={(e) => setRules(rules.map((x, j) => (j === i ? { ...x, prefix: e.target.value } : x)))} /></td>
                <td className="l"><select value={r.line} onChange={(e) => setRules(rules.map((x, j) => (j === i ? { ...x, line: e.target.value } : x)))}>
                  {lines.map((l) => <option key={l}>{l}</option>)}</select></td>
                <td><button className="small danger secondary" onClick={() => setRules(rules.filter((_, j) => j !== i))}>Remove</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2>Bill types found in the data</h2>
        <div className="tbl-wrap" style={{ maxHeight: 560 }}>
          <table>
            <thead><tr><th className="l">Bill type</th><th>Lines</th><th className="l">Reported under</th></tr></thead>
            <tbody>
              {m.data.bill_types.map((b: any) => (
                <tr key={b.bill_type}><td className="l">{b.bill_type}</td><td>{n0(b.count)}</td>
                  <td className="l"><span className={`badge ${b.line === "Others" ? "warn" : "info"}`}>{b.line}</span></td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
