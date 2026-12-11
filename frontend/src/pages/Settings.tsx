import { Link, useSearchParams } from "react-router-dom";
import { WasrebMapping } from "./WasrebMapping";
import { Locations, Services, Statuses } from "./RefSettings";
import { BillTypes, TariffCharges } from "./TariffCharges";
import { ApprovalLevels } from "./ApprovalLevels";
import { lazy, Suspense } from "react";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
const MapSettings = lazy(() => import("./MapSettings"));
import { n0, pct } from "../format";

const ConnectionSettings = lazy(() => import("../cis/Connections").then((m) => ({ default: m.ConnectionSettings })));

export default function Settings() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") || "places";
  const tariffs = useApi<any>(tab === "tariff" ? "/settings/tariffs" : null, [tab]);
  const t = tariffs.data;

  return (
    <>
      <PageHeader title="Settings" sub="Schemes, zones and routes; account statuses; service types; the tariff in force with its gazetted charges and billing criteria; bill types; new connection settings; every approval with its two-person rule and approvers; maps and directions; WASREB mapping." />
      <Tabs tabs={[["places", "Schemes, zones & routes"], ["statuses", "Account statuses"], ["services", "Service types"], ["tariff", "Tariff in force"], ["charges", "Tariff charges & criteria"], ["billtypes", "Bill types"], ["connections", "New connections"], ["approvals", "Approvals"], ["maps", "Maps & directions"], ["wasreb", "WASREB mapping"]]}
        value={tab} onChange={(v) => setSp({ tab: v })} />
      {tab === "places" && <Locations />}
      {tab === "statuses" && <Statuses />}
      {tab === "services" && <Services />}
      {tab === "wasreb" && <WasrebMapping />}
      {tab === "charges" && <TariffCharges />}
      {tab === "billtypes" && <BillTypes />}
      {tab === "approvals" && <ApprovalLevels />}
      {tab === "maps" && <Suspense fallback={<Loading />}><MapSettings /></Suspense>}
      {tab === "connections" && <Suspense fallback={<Loading />}><ConnectionSettings /></Suspense>}
      {tab === "tariff" && <><ErrorBox error={tariffs.error} />
        <div className="card">
          <h2>Tariff in force today{t?.name ? `: ${t.name}` : ""}</h2>
          {!t ? <Loading /> : (
            <>
              {Object.entries(t.graduated).map(([cat, blocks]: any) => (
                <div key={cat}>
                  <h3>{cat}</h3>
                  <table><tbody>{blocks.map((b: any, i: number) => (
                    <tr key={i}><td className="l">{n0(b.from)} – {b.to === null ? "above" : n0(b.to)} m³</td><td>KES {b.rate} / m³</td></tr>))}</tbody></table>
                </div>
              ))}
              <h3>Flat rates and rules</h3>
              <table><tbody>
                {Object.entries(t.flat).map(([k, v]: any) => <tr key={k}><td className="l">{k}</td><td>KES {v} / m³</td></tr>)}
                <tr><td className="l">Sewer volume</td><td>{pct(t.sewer_ratio, 0)} of water volume</td></tr>
                <tr><td className="l">Sanitation levy</td><td>{pct(t.sanitation_levy_rate, 0)} of water bill</td></tr>
                <tr><td className="l">Sewer only, billed by houses</td><td>KES {t.sewer_per_house} / house</td></tr>
                <tr><td className="l">Exhauster charge</td><td>KES {n0(t.exhauster_charge)}</td></tr>
                <tr><td className="l">W&amp;S ON + ACTUAL + zero consumption</td><td>{t.use_true_actual_average ? "avg of last 6 true ACTUAL (v5)" : "avg of last 6 ACTUAL incl. zeros (v3)"}</td></tr>
                <tr><td className="l">Consumption spike flag</td><td>&gt; {pct(t.spike_pct, 0)} and ≥ {t.spike_min_m3} m³</td></tr>
              </tbody></table>
              <div className="muted" style={{ marginTop: 10 }}>Tariff versions are managed under <Link to="/config/tariffs">System → Tariffs</Link>; the validation switches above are set in the <code>.env</code> file.</div>
            </>
          )}
        </div></>}
    </>
  );
}
