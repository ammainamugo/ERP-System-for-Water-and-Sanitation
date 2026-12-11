import { useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { download, post, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { n0 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { UserBox } from "../cis/common";
import { has, lower, Prio, TicketStatus, useCrmOptions, when } from "./common";

const C1 = "#0a8fa3", C2 = "#c27c0e";       // received / resolved (palette validator: all checks pass, light surface)

export default function CrmDashboard() {
  const [days, setDays] = useState(30);
  const d = useApi<any>(`/crm/dashboard?days=${days}`, [days]);
  const k = d.data?.kpi ?? {};
  const pct = (x: number | null | undefined) => x === null || x === undefined ? "–" : `${x}%`;
  return (
    <>
      <PageHeader title="Customer care dashboard" sub="Open work, the service-charter clock and how customers rate us. Figures are for tickets you may see."
        actions={<div className="seg">{[7, 30, 90].map((n) => <button key={n} className={days === n ? "on" : ""} onClick={() => setDays(n)}>{n} days</button>)}</div>} />
      <ErrorBox error={d.error} />
      {!d.data ? <Loading /> : <>
        <div className="grid g4" style={{ marginBottom: 12 }}>
          <Link to="/crm/tickets?view=mine"><Stat label="My open tickets" value={n0(k.mine_open)} hint={`${n0(k.mine_breached)} overdue · ${n0(k.mine_resolved_7d)} resolved this week`} tone={k.mine_breached ? "bad" : undefined} click /></Link>
          <Link to="/crm/tickets?view=open"><Stat label="Open now" value={n0(k.open_now)} hint={`${n0(k.unassigned)} unassigned · ${n0(k.awaiting)} waiting`} click /></Link>
          <Link to="/crm/tickets?view=breached"><Stat label="Overdue" value={n0(k.breached_open)} tone={k.breached_open ? "bad" : "ok"} hint={`${n0(k.at_risk)} more at risk (75 % of time used)`} click /></Link>
          <Stat label={`Resolved in time (${days} d)`} value={pct(k.sla_pct)} tone={k.sla_pct === null ? undefined : k.sla_pct >= 90 ? "ok" : k.sla_pct >= 75 ? "warn" : "bad"} hint={`${n0(k.resolved_in_time)} of ${n0(k.resolved)} resolved · ${n0(k.received)} received`} />
        </div>
        <div className="grid g4" style={{ marginBottom: 14 }}>
          <Stat label="First reply in time" value={pct(k.fr_pct)} hint="P1 1 h · P2 4 h · P3/P4 12 h" />
          <Stat label="Resolved at first contact" value={pct(k.fcr_pct)} hint={`${n0(k.first_contact)} tickets`} />
          <Stat label="Average time to resolve" value={k.avg_hours === null ? "–" : `${k.avg_hours} h`} hint={`${n0(k.reopened)} reopened`} />
          <Stat label="Customer rating" value={k.csat === null ? "–" : `${k.csat} / 5`} hint={`${n0(k.csat_n)} ratings`} tone={k.csat === null ? undefined : k.csat >= 4 ? "ok" : k.csat >= 3 ? "warn" : "bad"} />
        </div>
        <div className="grid g2" style={{ alignItems: "start" }}>
          <div className="card"><b>Received and resolved per day</b>
            <div style={{ height: 240 }}><ResponsiveContainer><LineChart data={d.data.trend} margin={{ top: 10, right: 12, left: -16, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#eef1f5" /><XAxis dataKey="day" tickFormatter={(v) => String(v).slice(5)} tickLine={false} axisLine={false} fontSize={11} minTickGap={18} />
              <YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} /><Tooltip labelFormatter={(v) => String(v)} />
              <Legend iconType="plainline" wrapperStyle={{ fontSize: 12 }} />
              <Line type="monotone" dataKey="received" name="Received" stroke={C1} strokeWidth={2} dot={false} activeDot={{ r: 4 }} />
              <Line type="monotone" dataKey="resolved" name="Resolved" stroke={C2} strokeWidth={2} dot={false} activeDot={{ r: 4 }} /></LineChart></ResponsiveContainer></div></div>
          <div className="card"><b>Open tickets by age</b>
            <div style={{ height: 240 }}><ResponsiveContainer><BarChart data={[["< 1 day", "d0"], ["1–3 days", "d1"], ["3–7 days", "d3"], ["7–14 days", "d7"], ["14 days +", "d14"]].map(([l, kk]) => ({ l, n: d.data.ageing[kk] }))}
              margin={{ top: 10, right: 12, left: -16, bottom: 0 }}><CartesianGrid vertical={false} stroke="#eef1f5" /><XAxis dataKey="l" tickLine={false} axisLine={false} fontSize={11} />
              <YAxis allowDecimals={false} tickLine={false} axisLine={false} fontSize={11} /><Tooltip formatter={(v: any) => [n0(v), "open tickets"]} />
              <Bar dataKey="n" fill={C1} radius={[4, 4, 0, 0]} maxBarSize={44} /></BarChart></ResponsiveContainer></div>
            <div className="small-note">WASREB expects every complaint closed within 14 business days.</div></div>
        </div>
        <div className="grid g2" style={{ alignItems: "start", marginTop: 12 }}>
          <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Type</th><th>Received</th><th>Open</th><th>Overdue</th></tr></thead>
            <tbody>{d.data.by_category.map((r: any) => <tr key={r.category}><td className="l">{r.category}</td><td>{n0(r.received)}</td><td>{n0(r.open)}</td><td className={r.breached ? "t-bad" : ""}>{n0(r.breached)}</td></tr>)}</tbody></table></div>
          <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Team</th><th>Open</th><th>Unassigned</th><th>Overdue</th></tr></thead>
            <tbody>{d.data.by_dept.map((r: any) => <tr key={r.dept}><td className="l"><Link to={`/crm/tickets?view=open&dept=${r.dept}`}>{r.dept}</Link></td><td>{n0(r.open)}</td><td className={r.unassigned ? "t-warn" : ""}>{n0(r.unassigned)}</td><td className={r.breached ? "t-bad" : ""}>{n0(r.breached)}</td></tr>)}</tbody></table></div>
        </div>
        <div className="grid g2" style={{ alignItems: "start", marginTop: 12 }}>
          <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Officer</th><th>Open</th><th>Overdue</th><th>Resolved</th><th>In time</th><th>Rating</th></tr></thead>
            <tbody>{d.data.officers.map((r: any) => <tr key={r.officer}><td className="l">{r.officer}</td><td>{n0(r.open)}</td><td className={r.breached ? "t-bad" : ""}>{n0(r.breached)}</td><td>{n0(r.resolved)}</td>
              <td>{r.resolved ? `${Math.round(r.in_time * 100 / r.resolved)}%` : "–"}</td><td>{r.csat ?? "–"}</td></tr>)}{!d.data.officers.length && <tr><td colSpan={6} className="muted">No assigned tickets yet.</td></tr>}</tbody></table></div>
          <div className="card"><b>How customers reach us ({days} d)</b>
            <ul className="bars">{d.data.by_channel.map((c: any) => { const max = Math.max(...d.data.by_channel.map((x: any) => x.n), 1); return <li key={c.channel}><span>{c.label}</span><i style={{ width: `${c.n * 100 / max}%` }} /><b>{n0(c.n)}</b></li>; })}</ul>
            {d.data.escalations.length > 0 && <div className="small-note" style={{ marginTop: 8 }}>Open escalations: {d.data.escalations.map((e: any) => `L${e.level} ${e.n}`).join(" · ")} — <Link to="/crm/reports?tab=escalations">see the log</Link></div>}</div>
        </div>
      </>}
    </>
  );
}

export function CrmReports() {
  const o = useCrmOptions();
  const notify = useNotify();
  const sp = new URLSearchParams(window.location.search);
  const [tab, setTab] = useState(sp.get("tab") ?? "sla");
  const today = new Date().toISOString().slice(0, 10);
  const [start, setStart] = useState(new Date(Date.now() - 89 * 864e5).toISOString().slice(0, 10));
  const [end, setEnd] = useState(today);
  const [group, setGroup] = useState("category");
  const sla = useApi<any>(tab === "sla" ? `/crm/reports/sla?${qs({ start, end, group })}` : null, [tab, start, end, group]);
  const reg = useApi<any>(tab === "wasreb" ? `/crm/reports/regulator?${qs({ start, end })}` : null, [tab, start, end]);
  const esc = useApi<any[]>(tab === "escalations" ? "/crm/escalations?days=90" : null, [tab]);
  const integ = useApi<any>(tab === "integration" ? "/crm/reports/integration" : null, [tab]);
  return (
    <>
      <PageHeader title="Customer care reports" sub="Service-charter compliance by type, team, zone, channel or officer; the WASREB complaints return; escalations; and the Billing → CRM event link." actions={<UserBox />} />
      <div className="tabs">{[["sla", "Charter compliance"], ["wasreb", "WASREB return"], ["escalations", "Escalations"], ["integration", "Billing link"]].map(([k, l]) =>
        <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      {["sla", "wasreb"].includes(tab) && <div className="toolbar">
        <label className="f">From<input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label className="f">To<input type="date" value={end} max={today} onChange={(e) => setEnd(e.target.value)} /></label>
        {tab === "sla" && <label className="f">By<select value={group} onChange={(e) => setGroup(e.target.value)}>{[["category", "Type"], ["subcategory", "Issue"], ["dept", "Team"], ["zone", "Zone"], ["channel", "Channel"], ["priority", "Priority"], ["officer", "Officer"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>}
        <span className="spacer" /><button className="ghost" onClick={() => download(`/crm/reports/export?${qs({ start, end })}`)}><Icon name="download" size={15} /> All tickets (Excel)</button></div>}
      {tab === "sla" && (!sla.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">{group}</th><th>Received</th><th>Resolved</th><th>In time</th><th>% in time</th><th>Still open</th><th>Open overdue</th><th>Avg hours</th><th>Median hours</th><th>Reopened</th><th>Rating</th></tr></thead>
        <tbody>{sla.data.rows.map((r: any) => <tr key={r.label}><td className="l">{group === "channel" ? o?.lists?.channels?.[r.label] ?? r.label : r.label}</td><td>{n0(r.received)}</td><td>{n0(r.resolved)}</td><td>{n0(r.in_time)}</td>
          <td className={r.pct === null ? "" : r.pct >= 90 ? "t-ok" : r.pct >= 75 ? "t-warn" : "t-bad"}>{r.pct === null ? "–" : `${r.pct}%`}</td><td>{n0(r.still_open)}</td><td className={r.open_breached ? "t-bad" : ""}>{n0(r.open_breached)}</td>
          <td>{r.avg_hours ?? "–"}</td><td>{r.median_hours ?? "–"}</td><td>{n0(r.reopened)}</td><td>{r.csat ?? "–"}</td></tr>)}</tbody>
        <tfoot><tr><th className="l">Total</th><th>{n0(sla.data.total.received)}</th><th>{n0(sla.data.total.resolved)}</th><th>{n0(sla.data.total.in_time)}</th><th>{sla.data.total.pct === null ? "–" : `${sla.data.total.pct}%`}</th>
          <th>{n0(sla.data.total.still_open)}</th><th>{n0(sla.data.total.open_breached)}</th><th colSpan={2} /><th>{n0(sla.data.total.reopened)}</th><th /></tr></tfoot></table></div>)}
      {tab === "wasreb" && (!reg.data ? <Loading /> : <>
        <div className="callout" style={{ marginBottom: 10 }}>{reg.data.note}</div>
        <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">Month</th><th>Complaints received</th><th>Resolved</th><th>Resolved in charter time</th><th>% resolved</th><th>% in time</th><th>Took over 14 days</th></tr></thead>
          <tbody>{reg.data.months.map((m: any) => <tr key={m.month}><td className="l">{m.month}</td><td>{n0(m.received)}</td><td>{n0(m.resolved)}</td><td>{n0(m.in_time)}</td><td>{m.pct_resolved ?? "–"}%</td><td><b>{m.pct_in_time ?? "–"}%</b></td><td>{n0(m.over_14_days)}</td></tr>)}</tbody></table></div>
        <div className="card" style={{ padding: 0 }}><table><thead><tr><th className="l">Month</th><th className="l">Type</th><th>Received</th><th>Resolved</th><th>In time</th><th>Over 14 days</th></tr></thead>
          <tbody>{reg.data.rows.map((r: any) => <tr key={r.month + r.category}><td className="l">{r.month}</td><td className="l">{r.category}</td><td>{n0(r.received)}</td><td>{n0(r.resolved)}</td><td>{n0(r.in_time)}</td><td>{n0(r.over_14_days)}</td></tr>)}</tbody></table></div></>)}
      {tab === "escalations" && (!esc.data ? <Loading /> : <div className="card" style={{ padding: 0 }}><table>
        <thead><tr><th className="l">When</th><th className="l">Ticket</th><th className="l">Level</th><th className="l">Why</th><th className="l">Told</th><th className="l">Ticket now</th><th className="l">Acknowledged</th></tr></thead>
        <tbody>{esc.data.map((e) => <tr key={e.id}><td className="l small-note">{when(e.at)}</td><td className="l mono"><Link to={`/crm/tickets?ref=${e.ref}`}>{e.ref}</Link> <Prio p={e.priority} /><div className="small-note">{e.sub_name}</div></td>
          <td className="l"><span className={`badge ${e.level >= 3 ? "bad" : e.level ? "warn" : ""}`}>L{e.level}</span></td><td className="l">{lower(e.trigger.split(":")[0])} {e.trigger.split(":")[1]}</td><td className="l small-note">{e.notified_to}</td>
          <td className="l"><TicketStatus s={e.status} /> <span className="small-note">{e.assigned_to ?? ""}</span></td>
          <td className="l">{e.acknowledged_by ? <span className="small-note">{e.acknowledged_by}: {e.action_taken}</span> : has(o, "crm_reports", "add") &&
            <button className="ghost small" onClick={async () => { const a = window.prompt("Action taken"); if (a) { await post(`/crm/escalations/${e.id}/acknowledge`, { action: a }); esc.reload(); } }}>Acknowledge</button>}</td></tr>)}
          {!esc.data.length && <tr><td colSpan={7} className="muted">No escalations in 90 days.</td></tr>}</tbody></table></div>)}
      {tab === "integration" && (!integ.data ? <Loading /> : <div className="card">
        <p>Billing publishes account, payment, bill and adjustment events into <code>integration.events</code> in the same database transaction as the change. The CRM reads them in order and remembers where it stopped (<code>integration.offsets</code>), so nothing is lost or handled twice — even after a restart.</p>
        <dl className="kv"><dt>Last event handled</dt><dd>#{integ.data.offset}</dd><dt>Latest event</dt><dd>#{integ.data.latest_event}</dd><dt>Waiting</dt><dd className={integ.data.lag > 50 ? "t-warn" : ""}>{n0(integ.data.lag)}</dd><dt>Last run</dt><dd>{when(integ.data.last_run)}</dd></dl>
        <button style={{ marginTop: 10 }} onClick={async () => { const r = await post("/crm/reports/integration/run"); notify({ tone: "success", title: "CRM clock run", text: `${r.events} events, ${r.escalated} escalations, ${r.sent} messages` }); integ.reload(); }}>Run now</button>
      </div>)}
    </>
  );
}
