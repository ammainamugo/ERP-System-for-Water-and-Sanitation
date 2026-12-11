import { useCallback, useMemo, useState } from "react";
import { get, qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { n0 } from "../format";
import { useNotify } from "../notify";
import { directions } from "./common";
import MapView, { Pt } from "./MapView";
import { statusGroup, useRefData } from "../refdata";

const LAYERS: [string, string][] = [["status", "Account status"], ["debt", "Amount owed"], ["readings", "This month's reading"], ["work", "Open field work"]];
/** Colours by status group (Settings → Account statuses decides which group each status is in). */
const GROUP_C: [string, string, string][] = [["ACTIVE", "active", "#12805c"], ["PENDING", "pending connection", "#D9480F"], ["CHECK", "check meter", "#7A5AF8"],
  ["DISCONNECTED", "disconnected", "#B42318"], ["DORMANT", "dormant", "#9AA5B1"], ["CLOSED", "closed", "#475467"], ["OTHER", "other", "#1E73BE"]];
const GC: Record<string, string> = Object.fromEntries(GROUP_C.map(([g, , c]) => [g, c]));
const READ_C: Record<string, string> = { OK: "#12805c", ACCEPTED: "#12805c", CORRECTED: "#12805c", FLAGGED: "#B42318", REREAD: "#D9480F", ESTIMATE: "#1E73BE", SERVICE: "#D9480F" };
const WORK_C: Record<string, string> = { "meter job": "#7A5AF8", servicing: "#D9480F", disconnection: "#B42318", reconnection: "#12805c" };
const debtC = (v?: number) => v == null || v <= 0 ? "#9AA5B1" : v < 2000 ? "#F7B955" : v < 10000 ? "#E8590C" : v < 50000 ? "#B42318" : "#6B0F0F";

export default function MeterMap() {
  const notify = useNotify();
  const opts = useApi<any>("/cis/accounts/options");
  const [layer, setLayer] = useState("status");
  const ref = useRefData();
  const [zone, setZone] = useState("");
  const [route, setRoute] = useState("");
  const d = useApi<any>(`/cis/map/points?${qs({ layer, zone, route })}`, [layer, zone, route]);
  const [q, setQ] = useState("");
  const [focus, setFocus] = useState<any>(null);
  const [found, setFound] = useState<any>(null);
  const color = useCallback((p: Pt) => layer === "status" ? GC[statusGroup(ref, p.s)] ?? "#475467"
    : layer === "debt" ? debtC(p.v) : layer === "readings" ? (p.v ? READ_C[p.v] ?? "#475467" : "#D0D5DD")
    : p.v ? WORK_C[p.v] ?? "#475467" : "#D0D5DD", [layer, ref]);
  const points = useMemo(() => {
    const pts: Pt[] = d.data?.points ?? [];
    return layer === "work" ? pts.filter((p) => p.v) : pts;
  }, [d.data, layer]);
  const popup = useCallback((p: Pt) => `<b>${p.a}</b> · ${esc(p.n)}<br/>Meter ${esc(p.m ?? "–")} · ${esc(p.s ?? "")}<br/>${esc(p.z ?? "")} / ${esc(p.rt ?? "")}`
    + (layer === "debt" && p.v != null ? `<br/>Owes KES ${n0(p.v)}` : "") + (layer !== "status" && layer !== "debt" && p.v ? `<br/>${esc(String(p.v)).toLowerCase()}` : "")
    + `<br/><a href="${directions(p.y, p.x)}" target="_blank">Directions</a> · <a href="/cis/accounts/${p.a}">Account</a>`, [layer]);
  const locate = async () => {
    if (!q.trim()) return;
    try { const r = await get(`/cis/map/locate?${qs({ q })}`); setFound(r);
      if (r.latitude && Number(r.latitude) !== 0) setFocus({ y: Number(r.latitude), x: Number(r.longitude), zoom: 18 });
      else notify({ tone: "warning", title: `${r.acc_no} has no GPS position yet`, text: "It is recorded at the next reading, installation or visit with the phone app." }); }
    catch (e: any) { notify({ tone: "error", title: "Not found", text: e.message }); }
  };
  const legend = layer === "status" ? GROUP_C.map(([, l, c]) => [l, c]) : layer === "readings" ? [["read", "#12805c"], ["waiting for decision", "#B42318"], ["re-read / servicing", "#D9480F"], ["on average", "#1E73BE"], ["not read", "#D0D5DD"]]
    : layer === "work" ? Object.entries(WORK_C) : [["nothing owed", "#9AA5B1"], ["< 2,000", "#F7B955"], ["2,000–10,000", "#E8590C"], ["10,000–50,000", "#B42318"], ["50,000 +", "#6B0F0F"]];
  return (
    <>
      <PageHeader title="Meter map" sub="Every meter with a GPS position. Find a meter and get directions." />
      <div className="toolbar">
        <label className="f">Show<select value={layer} onChange={(e) => setLayer(e.target.value)}>{LAYERS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label className="f">Zone<select value={zone} onChange={(e) => { setZone(e.target.value); setRoute(""); }}><option value="">All</option>{(opts.data?.zones ?? []).map((z: string) => <option key={z}>{z}</option>)}</select></label>
        <label className="f">Route<select value={route} onChange={(e) => setRoute(e.target.value)}><option value="">All</option>{(opts.data?.routes ?? []).filter((r: any) => !zone || r.zone === zone).map((r: any) => <option key={r.zone + r.route} value={r.route}>{r.route}</option>)}</select></label>
        <label className="f">Trace a meter<input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && locate()} placeholder="Account, meter serial or name" /></label>
        <button className="secondary" onClick={locate}>Find</button>
        <span className="spacer" />
        {d.data && <span className="muted">{n0(points.length)} shown · {n0(d.data.with_gps)} of {n0(d.data.accounts)} accounts have GPS ({(d.data.with_gps / d.data.accounts * 100).toFixed(0)}%)</span>}
      </div>
      <ErrorBox error={d.error} />
      {found && <div className="callout info" style={{ marginBottom: 10 }}><b>{found.acc_no}</b> · {found.name} · meter {found.meter_no ?? "–"} · {found.zone} / {found.route} {found.plot_no ? `· plot ${found.plot_no}` : ""} {found.landmark ?? ""}
        {found.latitude && Number(found.latitude) !== 0 && <> · <a href={directions(found.latitude, found.longitude)} target="_blank" rel="noreferrer">Directions</a></>}</div>}
      {!d.data ? <Loading what="Loading the map" /> : <MapView points={points} color={color} popup={popup} focus={focus} height="calc(100vh - 260px)" />}
      <div className="map-legend">{legend.map(([k, c]) => <span key={k}><i style={{ background: c as string }} />{String(k).toLowerCase().replace("_", " ")}</span>)}</div>
    </>
  );
}

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));
