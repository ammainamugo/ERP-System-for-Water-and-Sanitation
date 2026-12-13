/** v4.32: Admin → Phase gates. No phase is declared done on opinion: each exit test runs live, shows its evidence and problems,
 * and only the phase's named owner signs it off while it passes. */
import { useState } from "react";
import { post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime } from "../format";
import { useNotify } from "../notify";

export default function PhaseGates() {
  const { me, can } = useAuth();
  const d = useApi<any>("/admin/phase-gates");
  const notify = useNotify();
  const [tb, setTb] = useState({ month: "", csv: "" });
  const act = async (fn: () => Promise<any>, ok: string) => { try { await fn(); notify({ tone: "success", title: "Done", text: ok }); d.reload(); } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  if (!d.data) return <><ErrorBox error={d.error} /><Loading /></>;
  const days = Math.ceil((new Date(d.data.cutover).getTime() - Date.now()) / 864e5);
  return <>
    <PageHeader title="Phase gates" sub={`Each phase's exit test runs live against the data. Cut-over ${d.data.cutover}: ${days} days to go.`} />
    <div style={{ display: "grid", gap: 10 }}>
      {d.data.gates.map((g: any) => <div key={g.phase} className="card" style={{ borderLeft: `6px solid ${g.passed ? "#16a34a" : "#dc2626"}` }}>
        <div style={{ display: "flex", gap: 10, alignItems: "baseline" }}><h3 style={{ margin: 0 }}>Phase {g.phase}: {g.title}</h3><span className={`badge ${g.passed ? "ok" : "bad"}`}>{g.passed ? "passes" : "does not pass"}</span>
          {g.signoff && <span className="badge ok">signed off by {g.signoff.signed_by} on {dateTime(g.signoff.at)}</span>}<div style={{ flex: 1 }} /><span className="small-note">checked {dateTime(g.checked_at)}</span></div>
        <div className="small-note">{g.detail}</div>
        {g.evidence.length > 0 && <ul style={{ margin: "6px 0" }}>{g.evidence.map((e: string, i: number) => <li key={i}>{e}</li>)}</ul>}
        {g.problems.length > 0 && <ul style={{ margin: "6px 0", color: "#b42318" }}>{g.problems.map((e: string, i: number) => <li key={i}>{e}</li>)}</ul>}
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}><span className="small-note">Owner: {g.owner ?? "not named"}</span>
          {can("phase_gates", "edit") && <button className="ghost small" onClick={() => { const u = prompt("Owner's user name"); if (u) act(() => put(`/admin/phase-gates/${g.phase}/owner`, { username: u }), "Owner named"); }}>Name the owner</button>}
          {g.passed && !g.signoff && g.owner === me?.username && <button className="small" onClick={() => act(() => post(`/admin/phase-gates/${g.phase}/sign`, { note: prompt("Note (optional)") ?? "" }), "Signed off")}>Sign off</button>}
          {g.signoff && can("phase_gates", "approve") && <button className="ghost small" onClick={() => { const n = prompt("Why withdraw the sign-off?"); if (n) act(() => post(`/admin/phase-gates/${g.phase}/withdraw`, { note: n }), "Withdrawn"); }}>Withdraw sign-off</button>}</div>
        {g.phase === 1 && can("phase_gates", "add") && <details style={{ marginTop: 8 }}><summary className="small-note">Import Business Central's trial balance for a month</summary>
          <input type="month" value={tb.month} onChange={(e) => setTb({ ...tb, month: e.target.value })} />
          <textarea rows={4} className="mono" style={{ width: "100%" }} placeholder={"account_no,balance\n1110,1250000.00"} value={tb.csv} onChange={(e) => setTb({ ...tb, csv: e.target.value })} />
          <button className="small" onClick={() => act(() => post("/admin/phase-gates/bc-trial-balance", { month: `${tb.month}-01`, csv: tb.csv }), "Imported")}>Import</button></details>}
      </div>)}
    </div>
  </>;
}
