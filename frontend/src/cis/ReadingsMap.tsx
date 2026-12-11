import { useCallback, useMemo, useState } from "react";
import { qs } from "../api";
import { ErrorBox, Loading, useApi } from "../components/ui";
import { n0 } from "../format";
import { directions } from "./common";
import MapView, { Pt } from "./MapView";

/** v4.12: where this month's meters were read — the reading's own GPS (field app), the uploaded coordinates report,
 *  or the account's recorded position — coloured by reading status. */
const COLORS: [string, string, string][] = [
  ["OK", "auto-passed", "#12805c"], ["ACCEPTED", "approved", "#0E9384"], ["CORRECTED", "approved (corrected)", "#0E9384"],
  ["FLAGGED", "waiting for approval", "#B42318"], ["REREAD", "field check", "#D9480F"], ["HELD", "held", "#7A5AF8"],
  ["ESTIMATE", "on average (not read)", "#1E73BE"], ["SERVICE", "average · servicing", "#F79009"], ["CARRIED", "carried", "#9AA5B1"]];
const C: Record<string, string> = Object.fromEntries(COLORS.map(([k, , c]) => [k, c]));
const LOC: Record<string, string> = { reading: "phone GPS at reading", upload: "uploaded coordinates", account: "account's recorded position" };
const esc = (s: any) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));

export default function ReadingsMap({ period, place }: { period: string; place: Record<string, string> }) {
  const [status, setStatus] = useState("");
  const [loc, setLoc] = useState("");
  const [q, setQ] = useState("");
  const d = useApi<any>(period ? `/cis/readings/map?${qs({ period, ...place, status, q })}` : null, [period, place.scheme, place.zone, place.route, place.exemption, status, q]);
  const points = useMemo(() => ((d.data?.points ?? []) as any[]).filter((p) => !loc || p.loc === loc) as Pt[], [d.data, loc]);
  const color = useCallback((p: any) => C[p.s] ?? "#475467", []);
  const popup = useCallback((p: any) => `<b>${esc(p.a)}</b> · ${esc(p.n)}<br/>${esc(p.z)} / ${esc(p.rt)}`
    + `<br/>${esc((COLORS.find(([k]) => k === p.s) ?? [p.s, p.s])[1])}${p.m3 != null ? ` · ${esc(p.m3)} m³` : ""}`
    + (p.e ? `<br/>Not read: ${esc(String(p.e).replace(/_/g, " ").toLowerCase())}` : "")
    + (p.f?.length ? `<br/>Flags: ${esc(p.f.join(", ").replace(/_/g, " ").toLowerCase())}` : "")
    + (p.xf ? `<br/>Old system: ${esc(p.xf)}` : "") + (p.t ? `<br/>Ticket <a href="/crm/tickets?ref=${esc(p.t)}">${esc(p.t)}</a>` : "")
    + `<br/><span style="color:#667085">${esc(p.src)} · ${esc(p.rd ?? "")} · position: ${esc(LOC[p.loc] ?? p.loc)}${p.mm ? " · meter no. differs" : ""}</span>`
    + `<br/><a href="${directions(p.y, p.x)}" target="_blank">Directions</a> · <a href="/cis/accounts/${esc(p.a)}">Account</a>`, []);
  return (
    <div className="card" style={{ padding: 12 }}>
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <label className="f">Status<select value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>
          <option value="ACTIVE">Active (billed)</option><option value="PENDING">Pending (decision / field check)</option>
          {COLORS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Position from<select value={loc} onChange={(e) => setLoc(e.target.value)}><option value="">Any</option>
          {Object.entries(LOC).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Find<input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account, name, meter" /></label>
        <span className="spacer" />
        {d.data && <span className="muted">{n0(points.length)} on the map · {n0(d.data.readings)} readings · {n0(d.data.no_position)} without a position
          {d.data.uploaded_without_reading ? ` · ${n0(d.data.uploaded_without_reading)} uploaded positions with no reading yet` : ""}</span>}
      </div>
      <ErrorBox error={d.error} />
      {!d.data ? <Loading what="Loading the map" /> : <MapView points={points} color={color} popup={popup} height="calc(100vh - 330px)" />}
      <div className="map-legend">{COLORS.map(([k, l, c]) => <span key={k}><i style={{ background: c }} />{l}</span>)}</div>
      {d.data && <p className="small-note">Positions: {Object.entries(d.data.by_source ?? {}).map(([k, v]: any) => `${LOC[k] ?? k} ${n0(v)}`).join(" · ") || "none"}.
        Upload the old system's METER READING COORDINATES report with “Import readings” to add positions.</p>}
    </div>
  );
}
