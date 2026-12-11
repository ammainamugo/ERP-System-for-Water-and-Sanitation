import { useState } from "react";
import { Line, LineChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useNavigate, useParams } from "react-router-dom";
import { ErrorBox, Loading, PageHeader, Tabs, useApi } from "../components/ui";
import { month, monthShort, n0, n2 } from "../format";
import { AccountDocuments } from "./Documents";

export default function Account() {
  const { acc } = useParams();
  const nav = useNavigate();
  const [q, setQ] = useState(acc ?? "");
  const [tab, setTab] = useState("listing");
  const res = useApi<any>(acc ? `/accounts/${encodeURIComponent(acc)}` : null);
  const a = res.data;
  const latest = a?.listing?.[0];
  const chart = a ? [...a.listing].filter((r: any) => r.stage === "POSTED").reverse()
    .map((r: any) => ({ m: monthShort(r.period), consp: r.consp, water: r.water })) : [];

  return (
    <>
      <PageHeader title="Account history" sub="Readings, bills, invoices, payments and adjustments for one account." />
      <form className="toolbar" onSubmit={(e) => { e.preventDefault(); if (q.trim()) nav(`/account/${q.trim()}`); }}>
        <label className="f">Account number<input type="text" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. 10100404" /></label>
        <button type="submit">Look up</button>
      </form>
      <ErrorBox error={res.error} />
      {acc && !a && !res.error && <Loading />}
      {a && latest && (
        <>
          <div className="grid g2">
            <div className="card">
              <h2>{latest.customer_name}</h2>
              <dl className="kv">
                <dt>Account</dt><dd>{a.acc_no}</dd>
                <dt>Zone / route</dt><dd>{latest.zone} / {latest.route}</dd>
                <dt>Category</dt><dd>{latest.category}</dd>
                <dt>Service</dt><dd>{latest.service}</dd>
                <dt>Status</dt><dd>{latest.acc_status}</dd>
                <dt>Closing balance</dt><dd>{n2(latest.closing_bal)}</dd>
                {a.sewer_method && <><dt>Sewer method</dt><dd>{a.sewer_method.billing_method} ({n0(a.sewer_method.houses)} houses)</dd></>}
              </dl>
              {a.validation?.[0] && (
                <>
                  <h3>Latest validation ({month(a.validation[0].period)})</h3>
                  <dl className="kv">
                    <dt>Rule</dt><dd>{a.validation[0].billing_note}</dd>
                    <dt>Rules water / sewer / levy</dt><dd>{n2(a.validation[0].computed_water)} / {n2(a.validation[0].computed_sewer)} / {n2(a.validation[0].computed_levy)}</dd>
                    <dt>Flags</dt><dd>{a.validation[0].flags.length ? a.validation[0].flags.join(", ") : "none"}</dd>
                  </dl>
                </>
              )}
            </div>
            <div className="card">
              <h2>Consumption (m³)</h2>
              <ResponsiveContainer width="100%" height={240}>
                <LineChart data={chart}>
                  <CartesianGrid stroke="#eef1f5" vertical={false} />
                  <XAxis dataKey="m" fontSize={10} />
                  <YAxis fontSize={11} width={40} />
                  <Tooltip />
                  <Line dataKey="consp" name="Consumption" stroke="#0f7b8a" strokeWidth={2} dot={{ r: 2 }} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
          <AccountDocuments acc={a.acc_no} months={Array.from(new Set(a.listing.filter((r: any) => r.stage === "POSTED").map((r: any) => r.period as string)))} />
          <div className="card">
            <Tabs value={tab} onChange={setTab} tabs={[["listing", `Billing (${a.listing.length})`], ["sales", `Invoices (${a.sales.length})`],
              ["collections", `Payments (${a.collections.length})`], ["adjustments", `Adjustments (${a.adjustments.length})`]]} />
            <div className="tbl-wrap">
              {tab === "listing" && <table>
                <thead><tr><th className="l">Month</th><th className="l">Stage</th><th className="l">Status</th><th className="l">Reading</th><th>Prev rdg</th><th>Cur rdg</th><th>Consp</th><th>Water</th><th>Sewer</th><th>Levy</th><th>Total bill</th><th>Closing bal</th></tr></thead>
                <tbody>{a.listing.map((r: any, i: number) => (
                  <tr key={i}><td className="l">{month(r.period)}</td><td className="l">{r.stage === "PRE" ? <span className="badge info">pre-billing</span> : "posted"}</td>
                    <td className="l">{r.acc_status}</td><td className="l">{r.reading ?? "–"}{r.exempt_type ? ` · ${r.exempt_type}` : ""}</td>
                    <td>{n0(r.prev_rdg)}</td><td>{n0(r.cur_rdg)}</td><td>{n2(r.consp)}</td><td>{n2(r.water)}</td><td>{n2(r.sewer)}</td>
                    <td>{n2(r.sanitation_levy)}</td><td>{n2(r.total_bill)}</td><td>{n2(r.closing_bal)}</td></tr>))}</tbody>
              </table>}
              {tab === "sales" && <table>
                <thead><tr><th className="l">Date</th><th className="l">Invoice</th><th className="l">Bill type</th><th>Amount</th><th>Balance</th></tr></thead>
                <tbody>{a.sales.map((r: any, i: number) => (
                  <tr key={i}><td className="l">{r.invo_date}</td><td className="l">{r.invoice_code}</td><td className="l">{r.bill_type}</td><td>{n2(r.amount)}</td><td>{n2(r.balance)}</td></tr>))}</tbody>
              </table>}
              {tab === "collections" && <table>
                <thead><tr><th className="l">Date</th><th className="l">Receipt</th><th className="l">Reference</th><th className="l">Bill type</th><th>Amount</th></tr></thead>
                <tbody>{a.collections.map((r: any, i: number) => (
                  <tr key={i}><td className="l">{r.rcpt_date}</td><td className="l">{r.rcpt_code}</td><td className="l">{r.reference}</td><td className="l">{r.bill_type}</td><td>{n2(r.amount)}</td></tr>))}</tbody>
              </table>}
              {tab === "adjustments" && <table>
                <thead><tr><th className="l">Date</th><th className="l">Type</th><th>Amount</th><th className="l">Particulars</th></tr></thead>
                <tbody>{a.adjustments.map((r: any, i: number) => (
                  <tr key={i}><td className="l">{r.adj_date}</td><td className="l">{r.adj_type}</td><td>{n2(r.amount)}</td><td className="l">{r.particulars}</td></tr>))}</tbody>
              </table>}
            </div>
          </div>
        </>
      )}
    </>
  );
}
