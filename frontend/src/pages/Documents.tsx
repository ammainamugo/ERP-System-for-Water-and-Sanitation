import { useEffect, useState } from "react";
import { openTab, qs } from "../api";
import { ErrorBox, PageHeader, PeriodSelect, useApi } from "../components/ui";
import { n0 } from "../format";

/** Customer documents for one account (bill, ledger, statement) and batch bills by zone / route. */
export function AccountDocuments({ acc, months }: { acc: string; months: string[] }) {
  const sorted = [...months].sort();
  const last = sorted[sorted.length - 1] ?? "";
  const [billMonth, setBillMonth] = useState(last);
  const [start, setStart] = useState(sorted[Math.max(0, sorted.length - 12)] ?? "");
  const [end, setEnd] = useState(last);
  useEffect(() => { setBillMonth(last); setStart(sorted[Math.max(0, sorted.length - 12)] ?? ""); setEnd(last); }, [acc, months.length]);
  if (!sorted.length) return null;
  return (
    <div className="card">
      <h2>Customer documents (PDF)</h2>
      <div className="toolbar">
        <PeriodSelect label="Bill month" value={billMonth} options={sorted} onChange={setBillMonth} />
        <button onClick={() => openTab(`/documents/bill?${qs({ acc, period: billMonth })}`)}>Water bill</button>
        <div style={{ width: 24 }} />
        <PeriodSelect label="From" value={start} options={sorted} onChange={setStart} />
        <PeriodSelect label="To" value={end} options={sorted} onChange={setEnd} />
        <button onClick={() => openTab(`/documents/ledger?${qs({ acc, start, end })}`)}>Customer ledger</button>
        <button onClick={() => openTab(`/documents/statement?${qs({ acc, start, end })}`)}>Account statement</button>
      </div>
      <div className="muted">Documents open in a new tab, ready to print or save.</div>
    </div>
  );
}

export default function Documents() {
  const periods = useApi<any>("/periods");
  const posted: string[] = periods.data?.posted ?? [];
  const [acc, setAcc] = useState("");
  const [accSet, setAccSet] = useState("");
  const [month, setMonth] = useState("");
  const [zone, setZone] = useState("");
  const [route, setRoute] = useState("");
  useEffect(() => { if (posted.length && !month) setMonth(posted[posted.length - 1]); }, [periods.data]);
  const routes = useApi<any[]>(month ? `/documents/routes?period=${month}` : null, [month]);
  const zoneList = Array.from(new Set((routes.data ?? []).map((r) => r.zone)));
  const routeList = (routes.data ?? []).filter((r) => r.zone === zone);
  const count = zone ? (route ? routeList.find((r) => r.route === route)?.n : routeList.reduce((a, r) => a + r.n, 0)) : null;

  return (
    <>
      <PageHeader title="Bills & statements" sub="Water bills, customer ledgers and account statements as PDF, in the billing system's layout." />
      <div className="card">
        <h2>One account</h2>
        <form className="toolbar" onSubmit={(e) => { e.preventDefault(); setAccSet(acc.trim()); }}>
          <label className="f">Account number<input type="text" value={acc} onChange={(e) => setAcc(e.target.value)} placeholder="e.g. 10200095" /></label>
          <button type="submit">Continue</button>
        </form>
      </div>
      {accSet && <AccountDocuments acc={accSet} months={posted} />}
      <div className="card">
        <h2>Batch water bills</h2>
        <div className="muted" style={{ marginBottom: 10 }}>One bill per page for every active account (ON / CONP) in a zone, or a single route.</div>
        <ErrorBox error={routes.error} />
        <div className="toolbar">
          <PeriodSelect label="Month" value={month} options={posted} onChange={(v) => { setMonth(v); }} />
          <label className="f">Zone
            <select value={zone} onChange={(e) => { setZone(e.target.value); setRoute(""); }}>
              <option value="">Choose a zone</option>{zoneList.map((z) => <option key={z}>{z}</option>)}
            </select>
          </label>
          <label className="f">Route
            <select value={route} onChange={(e) => setRoute(e.target.value)} disabled={!zone}>
              <option value="">All routes in the zone</option>
              {routeList.map((r) => <option key={r.route} value={r.route}>{r.route} ({r.n})</option>)}
            </select>
          </label>
          <button disabled={!zone} onClick={() => openTab(`/documents/bills?${qs({ period: month, zone, route })}`)}>
            Generate {count ? `${n0(count)} bills` : "bills"}
          </button>
        </div>
        {count && count > 1500 && <div className="muted">Large batches take a while (about 4 seconds per 100 bills).</div>}
      </div>
    </>
  );
}
