import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, qs } from "../api";
import { downloadCsv } from "../components/CascadeFilters";
import { ErrorBox, Loading, PageHeader, PeriodSelect, Stat, Tabs, useApi } from "../components/ui";
import { compact, month, n0 } from "../format";
import { Icon } from "../icons";

// validated pair (dataviz validator): credits teal, debits orange; net in the text ink
const CR_C = "#0b8fa3", DR_C = "#d9480f", NET_C = "#13294b";

type Filter = { label: string; period?: string; type?: string; zone?: string; reason?: string; category?: string };

export default function Adjustments() {
  const periods = useApi<any>("/periods");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [zone, setZone] = useState("");
  const [reason, setReason] = useState("");
  const [by, setBy] = useState("reason");
  const [pop, setPop] = useState<Filter | null>(null);
  useEffect(() => {
    const p = periods.data?.adjustments as string[] | undefined;
    if (p?.length && !end) { setEnd(p[p.length - 1]); setStart(p[Math.max(0, p.length - 12)]); }
  }, [periods.data]);
  const q = qs({ start, end, zone, reason });
  const rep = useApi<any>(start && end ? `/reports/adjustments?${q}` : null, [q]);
  const d = rep.data;
  const chart = useMemo(() => (d?.trend ?? []).map((r: any) => ({ ...r, m: month(r.period), crAbs: r.cr })), [d]);
  const open = (f: Filter) => setPop(f);
  const scope = [zone && `zone ${zone}`, reason && reason].filter(Boolean).join(" · ");

  return (
    <>
      <PageHeader title="Billing adjustments" sub="Debit and credit adjustments to accounts by month, reason and zone."
        actions={<button onClick={() => download(`/reports/adjustments/export?${q}`)} disabled={!start}><Icon name="download" size={15} /> Export Excel</button>} />
      {periods.data && (
        <div className="toolbar">
          <PeriodSelect label="From" value={start} options={periods.data.adjustments} onChange={setStart} />
          <PeriodSelect label="To" value={end} options={periods.data.adjustments} onChange={setEnd} />
          <label className="f">Zone<select value={zone} onChange={(e) => setZone(e.target.value)}>
            <option value="">All zones</option>{(d?.zones ?? []).map((z: string) => <option key={z}>{z}</option>)}</select></label>
          <label className="f">Reason<select value={reason} onChange={(e) => setReason(e.target.value)}>
            <option value="">All reasons</option>{(d?.reasons ?? []).map((z: string) => <option key={z}>{z}</option>)}</select></label>
        </div>
      )}
      <ErrorBox error={rep.error} />
      {!d ? <Loading /> : (
        <>
          <div className="grid g4" style={{ marginBottom: 14 }}>
            <Stat label="Adjustments" value={<button className="fig" onClick={() => open({ label: "All adjustments" })}>{n0(d.totals.n)}</button>} hint={`${n0(d.totals.accounts)} accounts`} />
            <Stat label="Debits (added to bills)" value={<button className="fig" onClick={() => open({ label: "Debit adjustments", type: "DR" })}>{compact(d.totals.dr)}</button>} />
            <Stat label="Credits (taken off bills)" value={<button className="fig" onClick={() => open({ label: "Credit adjustments", type: "CR" })}>{compact(d.totals.cr)}</button>} />
            <Stat label="Net effect on billing" value={compact(d.totals.net)} tone={d.totals.net < 0 ? "warn" : undefined} />
          </div>

          <div className="card">
            <h2 style={{ marginTop: 0 }}>Trend by month{scope && <span className="muted" style={{ fontWeight: 400, fontSize: 13 }}> · {scope}</span>}</h2>
            <p className="muted small-note" style={{ marginTop: -4 }}>Debits above the line, credits below, net as the line. Click a bar for its items.</p>
            <div style={{ height: 320 }}>
              <ResponsiveContainer>
                <ComposedChart data={chart} margin={{ left: 8, right: 16, top: 8 }} stackOffset="sign">
                  <CartesianGrid stroke="#eef1f5" vertical={false} />
                  <XAxis dataKey="m" tick={{ fontSize: 11.5 }} interval="preserveStartEnd" />
                  <YAxis tickFormatter={(v) => compact(v)} tick={{ fontSize: 11.5 }} width={64} />
                  <ReferenceLine y={0} stroke="#98a2b3" />
                  <Tooltip formatter={(v: any, k: any) => [n0(v), k]} labelStyle={{ fontWeight: 600 }}
                    content={({ active, payload, label }: any) => active && payload?.length ? (
                      <div className="card" style={{ padding: "8px 10px", margin: 0, fontSize: 12.5, boxShadow: "0 4px 14px rgba(16,24,40,.12)" }}>
                        <b>{label}</b>
                        <div style={{ color: DR_C }}>Debits: {n0(payload[0].payload.dr)} ({payload[0].payload.dr_n})</div>
                        <div style={{ color: CR_C }}>Credits: {n0(payload[0].payload.cr)} ({payload[0].payload.cr_n})</div>
                        <div>Net: <b>{n0(payload[0].payload.net)}</b> · {payload[0].payload.accounts} accounts</div>
                      </div>) : null} />
                  <Legend wrapperStyle={{ fontSize: 12.5 }} />
                  <Bar dataKey="dr" name="Debits" fill={DR_C} stackId="a" radius={[4, 4, 0, 0]} maxBarSize={28} cursor="pointer"
                    onClick={(e: any) => open({ label: `Debit adjustments · ${month(e.period)}`, period: e.period, type: "DR" })} />
                  <Bar dataKey="crAbs" name="Credits" fill={CR_C} stackId="a" radius={[0, 0, 4, 4]} maxBarSize={28} cursor="pointer"
                    onClick={(e: any) => open({ label: `Credit adjustments · ${month(e.period)}`, period: e.period, type: "CR" })} />
                  <Line dataKey="net" name="Net" stroke={NET_C} strokeWidth={2} dot={{ r: 3 }} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card">
            <h2 style={{ marginTop: 0 }}>By month</h2>
            <div className="tbl-wrap"><table>
              <thead><tr><th className="l">Month</th><th>DR count</th><th>DR amount</th><th>CR count</th><th>CR amount</th><th>Net</th><th>Accounts</th></tr></thead>
              <tbody>
                {[...d.trend].reverse().map((r: any) => {
                  const m = month(r.period);
                  return (
                    <tr key={r.period}><td className="l">{m}</td>
                      <td><Fig v={r.dr_n} onOpen={() => open({ label: `Debit adjustments · ${m}`, period: r.period, type: "DR" })} /></td>
                      <td><Fig v={r.dr} onOpen={() => open({ label: `Debit adjustments · ${m}`, period: r.period, type: "DR" })} /></td>
                      <td><Fig v={r.cr_n} onOpen={() => open({ label: `Credit adjustments · ${m}`, period: r.period, type: "CR" })} /></td>
                      <td><Fig v={r.cr} onOpen={() => open({ label: `Credit adjustments · ${m}`, period: r.period, type: "CR" })} /></td>
                      <td className="b"><Fig v={r.net} onOpen={() => open({ label: `All adjustments · ${m}`, period: r.period })} /></td>
                      <td>{n0(r.accounts)}</td></tr>);
                })}
                <tr className="total"><td className="l">Total</td><td>{n0(d.trend.reduce((a: number, r: any) => a + r.dr_n, 0))}</td><td>{n0(d.totals.dr)}</td>
                  <td>{n0(d.trend.reduce((a: number, r: any) => a + r.cr_n, 0))}</td><td>{n0(d.totals.cr)}</td><td>{n0(d.totals.net)}</td><td>{n0(d.totals.accounts)}</td></tr>
              </tbody>
            </table></div>
          </div>

          <div className="card">
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <h2 style={{ margin: 0 }}>Breakdown</h2>
              <Tabs tabs={[["reason", "By reason"], ["zone", "By zone"], ["category", "By category"]]} value={by} onChange={setBy} />
            </div>
            {by === "reason" && <p className="muted small-note">Reason is read from the particulars (e.g. "paid to this account instead of …" = misposted payment). Click a figure for the items.</p>}
            <Breakdown rows={by === "reason" ? d.by_reason : by === "zone" ? d.by_zone_t : d.by_category}
              head={by === "reason" ? "Reason" : by === "zone" ? "Zone" : "Category"}
              onOpen={(k, type) => open({ label: `${type === "DR" ? "Debit" : type === "CR" ? "Credit" : "All"} adjustments · ${k}`, type,
                ...(by === "reason" ? { reason: k } : by === "zone" ? { zone: k } : { category: k }) })} />
          </div>
        </>
      )}
      {pop && <ItemsModal f={pop} base={{ start, end, zone, reason }} onClose={() => setPop(null)} />}
    </>
  );
}

function Fig({ v, onOpen }: { v: number; onOpen: () => void }) {
  if (!v) return <span className="muted">–</span>;
  return <button className="fig" onClick={onOpen}>{n0(v)}</button>;
}

function Breakdown({ rows, head, onOpen }: { rows: any[]; head: string; onOpen: (k: string, type?: string) => void }) {
  const total = rows.reduce((a, r) => a + Math.abs(r.net), 0) || 1;
  return (
    <div className="tbl-wrap"><table>
      <thead><tr><th className="l">{head}</th><th>DR count</th><th>DR amount</th><th>CR count</th><th>CR amount</th><th>Net</th><th className="l" style={{ width: 160 }}>Share of net</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.k}><td className="l">{r.k}</td>
          <td><Fig v={r.dr_n} onOpen={() => onOpen(r.k, "DR")} /></td><td><Fig v={r.dr} onOpen={() => onOpen(r.k, "DR")} /></td>
          <td><Fig v={r.cr_n} onOpen={() => onOpen(r.k, "CR")} /></td><td><Fig v={r.cr} onOpen={() => onOpen(r.k, "CR")} /></td>
          <td className="b"><Fig v={r.net} onOpen={() => onOpen(r.k)} /></td>
          <td className="l"><div style={{ background: "#eef1f5", borderRadius: 4, height: 8, width: 140 }}>
            <div style={{ width: `${Math.round(Math.abs(r.net) / total * 100)}%`, background: r.net < 0 ? CR_C : DR_C, height: 8, borderRadius: 4 }} /></div></td></tr>))}
      </tbody>
    </table></div>);
}

function ItemsModal({ f, base, onClose }: { f: Filter; base: Record<string, string>; onClose: () => void }) {
  const q = qs({ ...base, zone: f.zone ?? base.zone, reason: f.reason ?? base.reason, type: f.type, period: f.period, category: f.category });
  const d = useApi<any>(`/reports/adjustments/items?${q}`, [q]);
  const [s, setS] = useState("");
  const [sort, setSort] = useState<{ k: string; dir: 1 | -1 }>({ k: "amount_abs", dir: -1 });
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [onClose]);
  const items = useMemo(() => {
    const all = (d.data?.items ?? []).filter((r: any) => !s || `${r.acc_no} ${r.name} ${r.particulars} ${r.zone} ${r.requested_by} ${r.reason}`.toLowerCase().includes(s.toLowerCase()));
    const val = (r: any) => (sort.k === "amount_abs" ? Math.abs(r.amount) : r[sort.k] ?? "");
    return [...all].sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * sort.dir);
  }, [d.data, s, sort]);
  const sum = items.reduce((a: number, r: any) => a + r.amount, 0);
  const th = (k: string, label: string, cls = "l") => <th className={cls} style={{ cursor: "pointer" }}
    onClick={() => setSort({ k, dir: sort.k === k ? (-sort.dir as 1 | -1) : -1 })}>{label}{sort.k === k ? (sort.dir < 0 ? " ▾" : " ▴") : ""}</th>;
  const cols = ["period", "acc_no", "name", "adj_date", "adj_type", "amount", "reason", "particulars", "zone", "category", "requested_by", "approver_1", "approver_2"];
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal wide drill" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="modal-head">
          <div style={{ flex: 1 }}><div className="crumbs"><b>{f.label}</b></div>
            <h2 style={{ margin: "4px 0 0" }}>{n0(sum)}<span className="muted" style={{ fontWeight: 400, fontSize: 14, marginLeft: 8 }}>{n0(items.length)} item(s)</span></h2></div>
          <input placeholder="Search account, name, particulars…" value={s} onChange={(e) => setS(e.target.value)} style={{ width: 260 }} />
          <button className="secondary" disabled={!items.length} onClick={() => downloadCsv(`adjustments ${f.label}.csv`, cols, items.map((r: any) => cols.map((c) => r[c])))}>
            <Icon name="download" size={15} /> CSV</button>
          <button className="ghost" onClick={onClose} aria-label="Close"><Icon name="x" size={18} /></button>
        </div>
        <ErrorBox error={d.error} />
        {!d.data ? <Loading /> : (
          <div className="tbl-wrap" style={{ maxHeight: "65vh" }}><table>
            <thead><tr>{th("period", "Month")}{th("acc_no", "Account")}{th("name", "Name")}{th("adj_date", "Date")}{th("adj_type", "Type")}
              {th("amount_abs", "Amount", "")}{th("reason", "Reason")}<th className="l">Particulars</th>{th("zone", "Zone")}{th("requested_by", "Requested by")}<th className="l">Approved by</th></tr></thead>
            <tbody>{items.map((r: any, i: number) => (
              <tr key={i}><td className="l">{month(r.period)}</td><td className="l"><Link to={`/account/${r.acc_no}`}>{r.acc_no}</Link></td>
                <td className="l">{r.name}</td><td className="l">{r.adj_date ?? "–"}</td>
                <td className="l"><span className={`badge ${r.adj_type === "CR" ? "ok" : "warn"}`}>{r.adj_type}</span></td>
                <td className="b">{n0(r.amount)}</td><td className="l" style={{ fontSize: 12 }}>{r.reason}</td>
                <td className="l" style={{ whiteSpace: "normal", minWidth: 260, fontSize: 12.5 }}>{r.particulars}</td>
                <td className="l">{r.zone}</td><td className="l">{r.requested_by}</td>
                <td className="l" style={{ fontSize: 12 }}>{[r.approver_1, r.approver_2].filter(Boolean).join(", ")}</td></tr>))}</tbody>
          </table></div>)}
        {d.data?.truncated && <p className="muted small-note">The first 5,000 items are shown; narrow the filter or use Export Excel for all.</p>}
      </div>
    </div>);
}
