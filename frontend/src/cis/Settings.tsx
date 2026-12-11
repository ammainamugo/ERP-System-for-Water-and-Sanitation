import { Link, useSearchParams } from "react-router-dom";
import { useEffect, useState } from "react";
import { post, put } from "../api";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import BillingPolicy, { POLICY_TABS } from "./BillingPolicy";
import { n2 } from "../format";
import { useNotify } from "../notify";
import { UserBox } from "./common";
import RoutePlumbers from "./RoutePlumbers";

const RULES: [string, string][] = [
  ["window", "Moving average: number of actual readings"],
  ["min_history", "Fewer actual readings than this: compare with the category norm (new account)"],
  ["estimate_months", "Billing on average: mean of the last N actual readings"],
  ["estimate_max_age_months", "…counting only actual readings from the last N months"],
  ["high_factor", "High: above the average × this"],
  ["low_factor", "Low: below the average × this"],
  ["abs_tolerance_m3", "…and at least this many m³ away from the average"],
  ["very_high_factor", "Very high (error): above the average × this"],
  ["z_score", "Statistically unusual: more than N standard deviations"],
  ["zero_min_avg", "Zero use flagged when the average is at least (m³)"],
  ["stuck_months", "Stuck meter: same reading for N months"],
  ["estimate_streak", "Needs an actual reading after N estimated bills"],
  ["new_account_factor", "New account: above the category median × this"],
  ["large_customer_m3", "Large customer (always reviewed, never estimated automatically) from m³/month"],
  ["range_months", "High / low also need the month outside the account's own min–max over N months"],
  ["repeat_escalate_month", "Meter not read: month of the field-verification / disconnection ticket"],
  ["check_meter_tolerance_pct", "Check meter vs its sub-meters: tolerance (%)"],
];
const REPEAT_HELP = "Month 1 of a run: flagged + a field-investigation ticket to the route's plumber. Following months: billed on average without review. Escalation month: flagged + a field-verification ticket (disconnection from the main if unresolved). No meter: billed on average from the first month, flagged the first month (afterwards only on ON accounts), with a disconnection / replacement ticket. Zero or low use is flagged only on the connected status; a water & sewer account at zero is not flagged (sewer is billed on its average).";

export default function CisSettings() {
  const notify = useNotify();
  const st = useApi<any>("/cis/status");
  const types = useApi<any[]>("/cis/bill-types");
  const series = useApi<any>("/cis/series");
  const [r, setR] = useState<any>(null);
  const [nt, setNt] = useState({ name: "", default_amount: "" });
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") ?? "validation";
  useEffect(() => { if (st.data) setR({ ...st.data.rules }); }, [st.data]);
  const save = async () => {
    const num = (v: any) => (typeof v === "string" && v.trim() !== "" && !isNaN(Number(v)) ? Number(v) : v);
    try { await put("/cis/rules", Object.fromEntries(Object.entries(r).map(([k, v]) => [k, num(v)]))); notify({ tone: "success", title: "Rules saved", text: "Use 'Validate again' on the readings page to apply them to this month's readings." }); st.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const saveType = async (t: any) => {
    try { await post("/cis/bill-types", t); types.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  return (
    <>
      <PageHeader title="Billing settings" sub="Everything a billing policy decides is a setting, not code: validation thresholds, screening rules and points, the approval matrix, field evidence, estimate policies, the cycle calendar, bill controls and numbering. Policy changes need a second person." actions={<UserBox />} />
      <Tabs value={tab} onChange={(t) => setSp({ tab: t })} tabs={[["validation", "Validation & charges"], ["plumbers", "Route plumbers"], ...POLICY_TABS]} />
      <ErrorBox error={st.error || types.error} />
      {tab === "plumbers" ? <RoutePlumbers /> : tab !== "validation" ? <BillingPolicy section={tab} /> :
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.2fr) minmax(0,1fr)", gap: 14 }}>
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Reading validation rules</h2>
          {!r ? <Loading /> : <>
            <table><tbody>{RULES.map(([k, l]) => <tr key={k}><td className="l">{l}</td>
              <td style={{ width: 110 }}><input type="number" step="any" value={r[k] ?? ""} onChange={(e) => setR({ ...r, [k]: e.target.value })} style={{ width: 90 }} /></td>
              <td className="small-note" style={{ width: 70 }}>{String(st.data.default_rules[k]) !== String(r[k]) ? `default ${st.data.default_rules[k]}` : ""}</td></tr>)}</tbody></table>
            <h3>Meter not read / exceptions</h3>
            <p className="small-note">{REPEAT_HELP}</p>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 14px", marginBottom: 8 }}>
              {Object.entries(st.data.exceptions as Record<string, string>).filter(([k]) => k !== "NO_METER").map(([k, l]) => {
                const on = (r.repeat_codes ?? []).includes(k);
                return <label key={k} style={{ display: "flex", gap: 4, alignItems: "center" }}><input type="checkbox" checked={on}
                  onChange={() => setR({ ...r, repeat_codes: on ? r.repeat_codes.filter((x: string) => x !== k) : [...(r.repeat_codes ?? []), k] })} />{l}</label>;
              })}
            </div>
            <label style={{ display: "flex", gap: 6, alignItems: "center" }}><input type="checkbox" checked={!!r.repeat_tickets} onChange={(e) => setR({ ...r, repeat_tickets: e.target.checked })} />Raise CRM tickets to the route's plumber (Route plumbers tab)</label>
            <label style={{ display: "flex", gap: 6, alignItems: "center" }}><input type="checkbox" checked={!!r.repeat_first_review} onChange={(e) => setR({ ...r, repeat_first_review: e.target.checked })} />First month not read also waits for an L1 approval (off: ticket only, billed on average)</label>
            <label style={{ display: "flex", gap: 6, alignItems: "center" }}><input type="checkbox" checked={!!r.range_check} onChange={(e) => setR({ ...r, range_check: e.target.checked })} />High / low only outside the account's own range</label>
            <label className="f" style={{ maxWidth: 260 }}>Connected status (zero / low use flagged only here)<input value={r.connected_status ?? ""} onChange={(e) => setR({ ...r, connected_status: e.target.value.toUpperCase() })} /></label>
            <p className="small-note">Expected use is the moving average of the account's own actual readings since it was opened. Accepted range = from max(0, min(average × low, average − tolerance)) to max(average × high, average + tolerance). Meters reported as covered, misty, stuck, broken and the like go to the servicing queue automatically.</p>
            <div style={{ display: "flex", gap: 8 }}><button onClick={save}>Save rules</button><button className="secondary" onClick={() => setR({ ...st.data.default_rules })}>Back to defaults</button></div>
          </>}
        </div>
        <div>
          <div className="card">
            <h2 style={{ marginTop: 0 }}>Document numbering</h2>
            {series.data ? <><p>Each series — BILL, SW, INV, CN, DN — has its own gapless sequence, continued from the last number already issued. Change it under <a href="?tab=numbering">Numbering</a>.</p>
              <p>Next numbers: {series.data.examples.map((e: string) => <code key={e} style={{ marginRight: 8 }}>{e}</code>)}</p></> : <Loading />}
          </div>
          <div className="card" style={{ padding: 0 }}>
            <div className="drill-bar"><b>Charges (bill types)</b><span className="spacer" /><Link to="/settings?tab=billtypes">Bill types</Link>&nbsp;·&nbsp;<Link to="/settings?tab=charges">Tariff charges</Link></div>
            <table><thead><tr><th className="l">Charge</th><th>Default KES</th><th className="l">Use</th><th>Active</th></tr></thead>
              <tbody>{(types.data ?? []).map((t) => <tr key={t.code}><td className="l">{t.name}</td><td>{t.periodic ? "tariff" : n2(t.default_amount)}</td>
                <td className="l small-note">{t.periodic ? "billing run" : "invoices"}</td>
                <td>{!t.periodic && <input type="checkbox" checked={t.active} onChange={(e) => saveType({ ...t, active: e.target.checked })} />}</td></tr>)}</tbody></table>
            <div style={{ display: "flex", gap: 8, padding: 12, alignItems: "end" }}>
              <label className="f" style={{ flex: 1 }}>New charge<input value={nt.name} onChange={(e) => setNt({ ...nt, name: e.target.value })} /></label>
              <label className="f">Default KES<input type="number" value={nt.default_amount} onChange={(e) => setNt({ ...nt, default_amount: e.target.value })} style={{ width: 110 }} /></label>
              <button disabled={!nt.name.trim()} onClick={() => { saveType({ name: nt.name, default_amount: nt.default_amount ? Number(nt.default_amount) : null }); setNt({ name: "", default_amount: "" }); }}>Add</button>
            </div>
          </div>
        </div>
      </div>}
    </>
  );
}
