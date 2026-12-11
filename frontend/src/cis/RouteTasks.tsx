import { useMemo, useState } from "react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { post, qs } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0, n2 } from "../format";
import { useNotify } from "../notify";
import { Modal } from "./common";

/** v4.12 Reading tasks: read vs unread with statistics; every number opens the meters behind it. */
const STATE: { key: string; label: string; color: string }[] = [
  { key: "READ", label: "Read / reported", color: "#12805c" },
  { key: "WAITING", label: "Waiting for a decision", color: "#B42318" },
  { key: "FIELD", label: "Field check / held", color: "#D9480F" },
  { key: "UNREAD", label: "Not read yet", color: "#98A2B3" },
];
const SC: Record<string, string> = Object.fromEntries(STATE.map((s) => [s.key, s.color]));
const lower = (x?: string | null) => (x ?? "").replace(/_/g, " ").toLowerCase();
const pct = (a: number, b: number) => (b ? `${(a * 100 / b).toFixed(1)}%` : "–");

export type RouteDialogMode = "ALL" | "READ" | "WAITING" | "UNREAD";

export default function RouteTasks({ routes, place, onOpenList, onDialog }: {
  routes: any[]; place: Record<string, string>;
  onOpenList: (route: string) => void; onDialog: (r: any, mode: RouteDialogMode) => void;
}) {
  const rows = useMemo(() => routes.filter((r) => (!place.scheme || r.scheme === place.scheme) && (!place.zone || r.zone === place.zone)
    && (!place.route || r.route === place.route)), [routes, place]);
  const t = useMemo(() => rows.reduce((a, r) => ({
    accounts: a.accounts + r.accounts, read: a.read + r.read, flagged: a.flagged + r.flagged,
    estimated: a.estimated + (r.estimated ?? 0), field: a.field + (r.field_check ?? 0),
  }), { accounts: 0, read: 0, flagged: 0, estimated: 0, field: 0 }), [rows]);
  const unread = Math.max(t.accounts - t.read, 0);
  const done = Math.max(t.read - t.flagged - t.field, 0);
  const slices = [{ key: "READ", value: done }, { key: "WAITING", value: t.flagged }, { key: "FIELD", value: t.field }, { key: "UNREAD", value: unread }]
    .filter((x) => x.value > 0);
  const complete = rows.filter((r) => r.read >= r.accounts).length;
  const N = (v: number, onClick?: () => void, tone?: string) => !v ? <span className="muted">–</span>
    : onClick ? <button className={`linkish ${tone ?? ""}`} onClick={onClick} title="Show these meters">{n0(v)}</button> : <>{n0(v)}</>;
  return (
    <>
      <div className="grid" style={{ gridTemplateColumns: "minmax(220px, 300px) minmax(0, 1fr)", gap: 14, marginBottom: 14 }}>
        <div className="card" style={{ margin: 0 }}>
          <b>Read vs not read</b>
          <div style={{ position: "relative", height: 210 }}>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={slices} dataKey="value" nameKey="key" innerRadius="58%" outerRadius="92%" paddingAngle={slices.length > 1 ? 1.5 : 0}
                  stroke="var(--card, #fff)" strokeWidth={2} isAnimationActive={false}>
                  {slices.map((s) => <Cell key={s.key} fill={SC[s.key]} />)}
                </Pie>
                <Tooltip formatter={(v: any, k: any) => [`${n0(Number(v))} meters (${pct(Number(v), t.accounts)})`, STATE.find((s) => s.key === k)?.label ?? k]} />
              </PieChart>
            </ResponsiveContainer>
            <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center", pointerEvents: "none", textAlign: "center" }}>
              <div><div style={{ fontSize: 24, fontWeight: 700 }}>{pct(t.read, t.accounts)}</div><div className="small-note">read or reported</div></div>
            </div>
          </div>
          <div className="map-legend" style={{ justifyContent: "center" }}>{STATE.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}</div>
        </div>
        <div className="card" style={{ margin: 0 }}>
          <b>Statistics</b>{(place.scheme || place.zone || place.route) && <span className="small-note"> — {[place.scheme, place.zone, place.route].filter(Boolean).join(" · ")}</span>}
          <table className="mini" style={{ marginTop: 6 }}><tbody>
            <tr><td className="l">Billable meters</td><td><b>{n0(t.accounts)}</b></td><td className="l small-note">{n0(rows.length)} routes · {n0(complete)} fully read</td></tr>
            <tr><td className="l"><i className="sdot" style={{ background: SC.READ }} /> Read or reported</td><td><b>{n0(t.read)}</b></td><td className="l small-note">{pct(t.read, t.accounts)} of meters</td></tr>
            <tr><td className="l" style={{ paddingLeft: 22 }}>… passed or approved</td><td>{n0(done - t.estimated)}</td><td className="l small-note">{pct(done - t.estimated, t.read)} of readings</td></tr>
            <tr><td className="l" style={{ paddingLeft: 22 }}>… on estimate (not read / billed on average)</td><td>{n0(t.estimated)}</td><td className="l small-note">{pct(t.estimated, t.read)} of readings</td></tr>
            <tr><td className="l"><i className="sdot" style={{ background: SC.WAITING }} /> Waiting for a decision</td><td><b>{n0(t.flagged)}</b></td><td className="l small-note">{pct(t.flagged, t.read)} of readings</td></tr>
            <tr><td className="l"><i className="sdot" style={{ background: SC.FIELD }} /> Field check / held</td><td>{n0(t.field)}</td><td className="l small-note">{pct(t.field, t.read)} of readings</td></tr>
            <tr><td className="l"><i className="sdot" style={{ background: SC.UNREAD }} /> Not read yet</td><td><b>{n0(unread)}</b></td><td className="l small-note">{pct(unread, t.accounts)} of meters · billed on the estimate policy if still unread at close</td></tr>
          </tbody></table>
        </div>
      </div>
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Zone</th><th className="l">Route</th><th>Meters</th><th>Read / reported</th><th>Progress</th><th>Waiting</th><th>Not read</th><th></th></tr></thead>
        <tbody>{rows.map((r: any) => {
          const left = Math.max(r.accounts - r.read, 0);
          return <tr key={r.zone + r.route}><td className="l">{r.zone}</td><td className="l">{r.route}</td>
            <td>{N(r.accounts, () => onDialog(r, "ALL"))}</td>
            <td>{N(r.read, () => onDialog(r, "READ"))}</td>
            <td style={{ minWidth: 140 }}><div className="bar-track" title={pct(r.read, r.accounts)}><div className="bar-fill" style={{ width: `${Math.min(100, r.read / Math.max(r.accounts, 1) * 100)}%` }} /></div></td>
            <td>{r.flagged ? <button className="badge bad" style={{ cursor: "pointer", border: 0 }} onClick={() => onDialog(r, "WAITING")} title="Show and decide the flagged readings">{n0(r.flagged)}</button> : "–"}</td>
            <td>{N(left, () => onDialog(r, "UNREAD"))}</td>
            <td style={{ whiteSpace: "nowrap" }}><button className="ghost small" onClick={() => onOpenList(r.route)}>Open</button>{" "}
              <button className="ghost small" disabled={!left} onClick={() => onDialog(r, "UNREAD")}>Pending ({n0(left)})</button></td></tr>;
        })}</tbody>
      </table></div></div>
    </>
  );
}

/** One route's meters: filter by state; flagged readings can be decided here (open one for every option, or in bulk). */
export function RouteDialog({ period, r, mode, tick, billed, onClose, onOpenReading, onRead, onChanged }: {
  period: string; r: any; mode: RouteDialogMode; tick: number; billed: boolean; onClose: () => void;
  onOpenReading: (id: number) => void; onRead: (acc: string) => void; onChanged: () => void;
}) {
  const notify = useNotify();
  const d = useApi<any>(`/cis/readings/route-meters?${qs({ period, route: r.route, zone: r.zone })}`, [period, r.route, r.zone, tick]);
  const [show, setShow] = useState<RouteDialogMode>(mode);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const all: any[] = d.data?.rows ?? [];
  const count = (k: RouteDialogMode) => k === "ALL" ? all.length : k === "READ" ? all.filter((x) => x.state !== "UNREAD").length : all.filter((x) => x.state === k).length;
  const list = all.filter((x) => (show === "ALL" || (show === "READ" ? x.state !== "UNREAD" : x.state === show))
    && (!q || `${x.acc_no} ${x.name} ${x.meter_no ?? ""}`.toLowerCase().includes(q.toLowerCase())));
  const waiting = list.filter((x) => x.state === "WAITING");
  const decide = async (action: string) => {
    if (!sel.size) return;
    setBusy(true);
    try {
      const res = await post("/cis/readings/decide", { ids: [...sel], action, note: note || undefined });
      notify({ tone: res.skipped?.length ? "warning" : "success", title: `${res.decided} reading(s): ${action.toLowerCase()}`,
        text: res.skipped?.length ? `${res.skipped.length} skipped — ${res.skipped[0].reason}` : `logged as ${res.batch}` });
      setSel(new Set()); onChanged();
    } catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  const averageAll = async () => {
    setBusy(true);
    try {
      const res = await post("/cis/readings/estimate-all", { period, tab: show === "UNREAD" ? "notread" : "flagged", route: r.route, zone: r.zone, note: note || undefined });
      notify({ tone: res.skipped_count ? "warning" : "success", title: `${n0(res.decided)} billed on average`, text: res.skipped_count ? `${n0(res.skipped_count)} skipped — ${res.skipped[0]?.reason ?? ""}` : "" });
      onChanged();
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
    setBusy(false);
  };
  const title = { ALL: "All meters", READ: "Read / reported", WAITING: "Waiting for a decision", UNREAD: "Pending: not read yet" }[show];
  return (
    <Modal wide onClose={onClose} title={<>{r.zone} · {r.route} <span className="small-note">— {title}</span></>}>
      <ErrorBox error={d.error} />
      <div className="chips" style={{ marginBottom: 8 }}>
        {(["ALL", "READ", "WAITING", "UNREAD"] as RouteDialogMode[]).map((k) => <button key={k} className={`chip ${show === k ? "on" : ""}`}
          onClick={() => { setShow(k); setSel(new Set()); }}>{{ ALL: "All meters", READ: "Read / reported", WAITING: "Waiting", UNREAD: "Not read" }[k]} <b>{n0(count(k))}</b></button>)}
      </div>
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <label className="f">Search<input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account, name or meter" /></label>
        {!billed && (show === "WAITING" || show === "UNREAD") && <>
          <label className="f" style={{ flex: 1, minWidth: 180 }}>Note<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="reason (kept with the decision)" /></label>
          {show === "WAITING" && <>
            <button disabled={busy || !sel.size} onClick={() => decide("ACCEPT")}>Approve as read ({sel.size})</button>
            <button className="secondary" disabled={busy || !sel.size} onClick={() => decide("ESTIMATE")}>Bill on estimate</button>
            <button className="secondary" disabled={busy || !sel.size} onClick={() => decide("REREAD")}>Send for re-read</button>
          </>}
          <button className="secondary" disabled={busy || !(show === "WAITING" ? waiting.length : list.length)} onClick={averageAll}>
            Bill all {show === "WAITING" ? "waiting" : "unread"} on average</button>
        </>}
      </div>
      {!d.data ? <Loading /> : <div className="tbl-wrap" style={{ maxHeight: "60vh" }}><table className="rows">
        <thead><tr>
          {show === "WAITING" && <th><input type="checkbox" checked={waiting.length > 0 && sel.size === waiting.length}
            onChange={(e) => setSel(e.target.checked ? new Set(waiting.map((x) => x.id)) : new Set())} /></th>}
          <th className="l">Account</th><th className="l">Meter</th><th className="l">State</th><th>Previous</th><th>Current</th><th>m³</th><th>Expected</th>
          <th className="l">Why</th><th className="l">Reader</th><th></th></tr></thead>
        <tbody>{list.map((x) => <tr key={x.acc_no} className={x.id ? "clickable" : undefined} onClick={() => x.id && onOpenReading(x.id)}>
          {show === "WAITING" && <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.has(x.id)}
            onChange={(e) => { const n = new Set(sel); if (e.target.checked) n.add(x.id); else n.delete(x.id); setSel(n); }} /></td>}
          <td className="l"><span className="mono">{x.acc_no}</span><div className="cell-sub">{x.name}</div></td>
          <td className="l mono">{x.meter_no ?? "–"}<div className="cell-sub">{x.acc_status}</div></td>
          <td className="l"><span className="badge"><i className="sdot" style={{ background: SC[x.state] }} />{x.state === "UNREAD" ? "not read" : lower(x.status)}</span>
            {x.level >= 4 && <div className="cell-sub">blocked</div>}</td>
          <td>{x.prev_rdg == null ? "–" : n0(x.prev_rdg)}</td><td>{x.cur_rdg == null ? "–" : n0(x.cur_rdg)}</td>
          <td>{x.consumption == null ? (x.billed_m3 == null ? "–" : <span title="billed on average">{n2(x.billed_m3)}*</span>) : n0(x.consumption)}</td>
          <td>{x.expected == null ? "–" : n2(x.expected)}</td>
          <td className="l small-note">{[x.exception_code && `not read: ${lower(x.exception_code)}`, ...(x.flags ?? []).filter((f: string) => !["NO_READING", "INACTIVE"].includes(f)).map(lower), x.ext_flag && `old system: ${lower(x.ext_flag)}`, x.ticket_ref].filter(Boolean).join(" · ") || ""}</td>
          <td className="l small-note">{x.reader ?? ""}{x.rdg_date ? <div>{x.rdg_date}</div> : null}</td>
          <td onClick={(e) => e.stopPropagation()}>{x.id ? <button className="ghost small" onClick={() => onOpenReading(x.id)}>{x.state === "WAITING" ? "Decide" : "View"}</button>
            : !billed && <button className="ghost small" onClick={() => onRead(x.acc_no)}>Enter reading</button>}</td>
        </tr>)}</tbody></table>
        {!list.length && <p className="muted" style={{ padding: 10 }}>Nothing here.</p>}</div>}
      <p className="small-note">Click a reading to see it in full — history, photo, map — and every decision: approve, correct, correct the previous reading, estimate, re-read, verify, hold or reject. * billed on average.</p>
    </Modal>
  );
}
