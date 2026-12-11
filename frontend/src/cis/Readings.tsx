import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { download, post, qs } from "../api";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import { dateTime, month, n0, n2 } from "../format";
import { Icon } from "../icons";
import { useNotify } from "../notify";
import { ConsumptionChart, Flags, MapBox, Modal, Status, UserBox, thisMonth } from "./common";
import { useAuth } from "../auth";
import { Th, useDebounced, useSort } from "../components/table";
import ManualReading, { GROUP_LABEL, GROUP_TONE, RangeBar } from "./ManualReading";
import { Risk, slaLeft } from "./M2C";
import { DataUpload } from "./Ledger";
import ReadingsMap from "./ReadingsMap";
import CheckMeters from "./CheckMeters";
import RouteTasks, { RouteDialog, RouteDialogMode } from "./RouteTasks";

const GROUP_OF: Record<string, string> = { OK: "ACTIVE", ACCEPTED: "ACTIVE", CORRECTED: "ACTIVE", ESTIMATE: "ACTIVE", SERVICE: "ACTIVE", CARRIED: "ACTIVE", FLAGGED: "PENDING", REREAD: "PENDING", HELD: "PENDING", CANCELLED: "CANCELLED", SUPERSEDED: "CANCELLED" };
const lower = (x?: string | null) => (x ?? "").replace(/_/g, " ").toLowerCase();
const STATUS_WORD: Record<string, string> = { OK: "auto-passed", ACCEPTED: "approved", CORRECTED: "approved with correction", ESTIMATE: "on estimate", SERVICE: "estimate · servicing", CARRIED: "carried forward", FLAGGED: "waiting for approval", REREAD: "field check", HELD: "held", CANCELLED: "cancelled / rejected", SUPERSEDED: "replaced" };
const TABLE_TABS = ["all", "synced", "flagged", "blocked", "approved", "reread", "verify", "estimated", "held", "billed", "cancelled"];
const TAB_LABEL: [string, string][] = [["all", "All"], ["notread", "Not read"], ["synced", "Synced (auto-pass)"], ["flagged", "Flagged"], ["blocked", "Blocked"], ["approved", "Approved"], ["reread", "Re-read"], ["verify", "Verification"], ["estimated", "Estimated"], ["held", "Held"], ["billed", "Billed"], ["cancelled", "Cancelled"]];
/** Reading status as people know it (Active / Pending / Cancelled) with the detail underneath. */
export function ReadingStatus({ s }: { s: string }) {
  const g = GROUP_OF[s] ?? "PENDING";
  return <span className="rs"><span className={`badge dot ${GROUP_TONE[g]}`}>{GROUP_LABEL[g]}</span><small>{STATUS_WORD[s] ?? s.toLowerCase()}</small></span>;
}

export default function Readings() {
  const notify = useNotify();
  const { can } = useAuth();
  const [adding, setAdding] = useState<string | null>(null);
  const [legend, setLegend] = useState(false);
  const cycles = useApi<any[]>("/cis/cycles");
  const status = useApi<any>("/cis/status");
  const [sp] = useSearchParams();
  const [period, setPeriod] = useState(sp.get("period") ?? "");
  useEffect(() => { if (cycles.data?.length && !period) setPeriod(cycles.data[0].period); }, [cycles.data]);
  const [tab, setTab] = useState(sp.get("tab") ?? "flagged");
  const [flag, setFlag] = useState("");
  const [qIn, setQIn] = useState("");
  const q = useDebounced(qIn, 300);
  const [route, setRoute] = useState("");
  const [scheme, setScheme] = useState("");
  const [zone, setZone] = useState("");
  const [exemption, setExemption] = useState("");
  const place = { scheme, zone, route, exemption };
  const filtered = TABLE_TABS.includes(tab) || tab === "notread" || tab === "map" || tab === "routes";
  const [routeDlg, setRouteDlg] = useState<{ r: any; mode: RouteDialogMode } | null>(null);
  const [tick, setTick] = useState(0);
  const facets = useApi<any>(period && filtered ? `/cis/readings/facets?${qs({ period, ...place })}` : null, [period, filtered, scheme, zone, route, exemption]);
  const sum = useApi<any>(period ? `/cis/readings/summary?${qs({ period })}` : null, [period]);
  const rows = useApi<any[]>(period && (TABLE_TABS.includes(tab) || tab === "notread") ? `/cis/readings?${qs({ period, tab, flag, q, ...place })}` : null, [period, tab, flag, q, scheme, zone, route, exemption]);
  const services = useApi<any[]>(tab === "svc" ? "/cis/services" : null, [tab]);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [open, setOpen] = useState<number | null>(sp.get("open") ? Number(sp.get("open")) : null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const [imported, setImported] = useState<any>(null);
  const cyc = cycles.data?.find((c) => c.period === period);
  const s = sum.data;
  const cnt = (k: string) => s?.by_status.find((x: any) => x.status === k)?.n ?? 0;
  const reload = () => { rows.reload(); sum.reload(); cycles.reload(); setSel(new Set()); setTick((t) => t + 1); };

  const openMonth = async () => {
    const last = cycles.data?.[0]?.period;
    const next = last ? (() => { const d = new Date(last); d.setMonth(d.getMonth() + 1); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-01`; })() : thisMonth();
    const p = window.prompt("Open the reading cycle for which month? (YYYY-MM-01)", next);
    if (!p) return;
    try { await post("/cis/cycles", { period: p }); setPeriod(p); cycles.reload(); notify({ tone: "success", title: `${month(p)} is open for readings` }); }
    catch (e: any) { notify({ tone: "error", title: "Could not open the month", text: e.message }); }
  };
  const bulk = async (action: string) => {
    if (!sel.size) return;
    setBusy(true);
    try { const r = await post("/cis/readings/decide", { ids: [...sel], action }); notify({ tone: r.skipped?.length ? "warning" : "success", title: `${r.decided} reading(s): ${action.toLowerCase()}`, text: r.skipped?.length ? `${r.skipped.length} skipped — ${r.skipped[0].reason}` : `logged as ${r.batch}` }); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  const upload = async (f: File) => {
    const fd = new FormData(); fd.append("file", f); fd.append("period", period);
    setBusy(true);
    notify({ tone: "info", title: `Importing ${f.name}…`, text: "Every row is screened like a field reading: a full month takes a few minutes." });
    try { const r = await post("/cis/readings/import", fd); setImported({ ...r, file: f.name });
      notify({ tone: r.error_count ? "warning" : "success", title: r.kind === "coordinates" ? `${r.located ?? 0} meter position(s) loaded` : `Imported ${r.readings ?? 0} reading(s)`,
        text: `${r.flagged ?? 0} flagged · ${r.located ?? 0} positions · ${r.tickets ?? 0} tickets · ${r.error_count ?? 0} problem row(s)` }); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Import failed", text: e.message }); }
    setBusy(false);
  };

  if (status.data && !status.data.migrated) return (
    <>
      <PageHeader title="Meter readings" sub="Readings from the field app, the customer portal and uploads, screened before billing (volumes in m³)." />
      <div className="card"><p>The customer accounts have not been set up yet. Load them from the billing listings first.</p>
        <Link to="/cis/accounts"><button>Go to customer accounts</button></Link></div>
    </>
  );

  const list = rows.data ?? [];
  const srt = useSort<any>(list);
  const quick = async (id: number, action: string) => {
    setBusy(true);
    try { await post(`/cis/readings/${id}/decide`, { action }); notify({ tone: "success", title: action === "ACCEPT" ? "Approved as read" : action === "ESTIMATE" ? "Billed on estimate" : "Sent for re-read" }); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  return (
    <>
      <PageHeader title="Reading workbench"
        sub="Every reading of the cycle in one grid. Each is screened at sync — a 0–100 risk score from the rules — and either auto-passes or waits for the approver its score, bill impact and customer require."
        actions={<><UserBox />
          <DataUpload dataset="listing" label="Upload past readings" onDone={reload} />
          <button className="secondary" onClick={openMonth}>Open month</button>
          {can("cis_readings", "add") && <button disabled={!period || cyc?.status === "BILLED"} onClick={() => setAdding("")}><Icon name="plus" size={15} /> Add reading</button>}</>} />
      <div className="toolbar">
        <label className="f">Month<select value={period} onChange={(e) => { setPeriod(e.target.value); setSel(new Set()); }}>
          {(cycles.data ?? []).map((c) => <option key={c.period} value={c.period}>{month(c.period)} · {c.status.toLowerCase()}</option>)}
        </select></label>
        {cyc && <Status s={cyc.status} />}
        <span className="spacer" />
        <button className="ghost" disabled={!period} onClick={() => download(`/cis/readings/template?${qs({ period, route })}`)}><Icon name="download" size={15} /> Reading sheet</button>
        <button className="ghost" disabled={!period || cyc?.status === "BILLED" || busy} onClick={() => file.current?.click()}><Icon name="upload" size={15} /> {busy ? "Importing…" : "Import readings / coordinates"}</button>
        <input ref={file} type="file" accept=".xlsx,.csv" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f); e.target.value = ""; }} />
        <button className="ghost" disabled={!period || cyc?.status === "BILLED"} onClick={async () => { const r = await post(`/cis/cycles/${period}/revalidate`); notify({ tone: "info", title: `${r.readings} reading(s) validated again` }); reload(); }}>Validate again</button>
        <Link to="/cis/approvals"><button className="ghost">My approvals</button></Link>
        <Link to={`/cis/billing?period=${period}`}><button disabled={!period}>Bill run →</button></Link>
      </div>
      <ErrorBox error={cycles.error || sum.error} />
      {!cycles.data ? <Loading /> : !cycles.data.length ? (
        <div className="card"><p>No reading cycle yet. Open the month to start taking readings (field app at <a href="/field" target="_blank">/field</a>, or import a reading sheet).</p></div>
      ) : !s ? <Loading /> : (
        <>
          <div className="progress-strip">
            <div className="ring" style={{ ["--p" as any]: `${Math.min(100, s.read / Math.max(s.billable, 1) * 100)}` }}><span>{(s.read / Math.max(s.billable, 1) * 100).toFixed(0)}%</span></div>
            <div><b>{n0(s.read)}</b> of <b>{n0(s.billable)}</b> billable meters read or reported for {month(period)}
              <div className="seg-bar">{[["ACTIVE", cnt("OK") + cnt("ACCEPTED") + cnt("CORRECTED") + cnt("ESTIMATE") + cnt("SERVICE")], ["PENDING", cnt("FLAGGED") + cnt("REREAD")], ["UNREAD", Math.max(s.billable - s.read, 0)]].map(([k, v]: any) =>
                <div key={k} className={`sb ${k.toLowerCase()}`} style={{ flexGrow: v }} title={`${k.toLowerCase()}: ${n0(v)}`} />)}</div></div>
            <button className="ghost small" onClick={() => setLegend(!legend)}><Icon name="info" size={15} /> What do Active, Pending and Cancelled mean?</button>
          </div>
          {legend && <div className="legend-card">{Object.entries(s.status_help ?? {}).map(([k, v]: any) => <div key={k}><span className={`badge dot ${GROUP_TONE[k]}`}>{GROUP_LABEL[k]}</span><p>{v}</p></div>)}
            <div><span className="badge">Methods</span><p>{Object.values(s.methods ?? {}).join(" · ")}</p></div></div>}
          <div className="grid g5" style={{ marginBottom: 14 }}>
            <Stat click onClick={() => setTab("all")} label="Billable meters" value={n0(s.billable)} hint={`${n0(s.read)} read or reported (${(s.read / Math.max(s.billable, 1) * 100).toFixed(1)}%)`} />
            <Stat click onClick={() => setTab("synced")} label="Auto-passed" value={n0(cnt("OK"))} tone="ok" hint={`${(cnt("OK") * 100 / Math.max(s.read, 1)).toFixed(0)}% of readings with no human touch · ${n0(cnt("ACCEPTED") + cnt("CORRECTED"))} approved`} />
            <Stat click onClick={() => setTab("flagged")} label="Waiting for approval" value={n0(cnt("FLAGGED"))} tone={cnt("FLAGGED") ? "bad" : "ok"}
              hint={(s.levels ?? []).map((l: any) => `${l.level >= 4 ? "blocked" : "L" + l.level} ${l.n}`).join(" · ") || "none"} />
            <Stat click onClick={() => setTab("estimated")} label="On estimate" value={n0(cnt("ESTIMATE") + cnt("SERVICE"))} hint={`${n0(s.tabs?.reread ?? 0)} re-reads · ${n0(s.tabs?.verify ?? 0)} verifications open`} />
            <Stat click onClick={() => setTab("notread")} label="Not read yet" value={n0(s.tabs?.notread ?? Math.max(s.billable - s.read, 0))} hint="billed on an estimate policy if still unread at cycle close" tone={s.billable - s.read > 0 ? "warn" : undefined} />
          </div>
          <Tabs value={tab} onChange={(t) => { setTab(t); setSel(new Set()); }} tabs={[...TAB_LABEL.map(([k, l]) => [k, `${l} (${n0(s.tabs?.[k] ?? 0)})`] as [string, string]),
            ["routes", "Reading tasks"], ["svc", "Meter servicing"], ["map", "Map"], ["check", "Check meters"]]} />
          {filtered && <ReadingFilters f={facets.data} place={place} notRead={tab === "notread"}
            set={(k, v) => { const next: any = k === "*" ? { scheme: "", zone: "", route: "", exemption: "" } : { ...place, [k]: v };
              if (k === "scheme") { next.zone = ""; next.route = ""; } if (k === "zone") next.route = "";
              setScheme(next.scheme); setZone(next.zone); setRoute(next.route); setExemption(next.exemption); setSel(new Set()); }} />}
          {(TABLE_TABS.includes(tab) || tab === "notread") && cyc?.status !== "BILLED" &&
            <BulkAverage period={period} body={{ tab, flag, q, ...place }} notRead={tab === "notread"}
              pending={tab === "notread" ? (rows.data ?? []).length : (rows.data ?? []).filter((r: any) => ["FLAGGED", "HELD", "REREAD"].includes(r.status)).length}
              onDone={() => { setSel(new Set()); reload(); }} />}
          {tab === "map" && <ReadingsMap period={period} place={place} />}
          {tab === "check" && <CheckMeters period={period} />}

          {tab === "notread" && <NotRead rows={rows.data} loading={rows.loading} q={qIn} setQ={setQIn} onRead={(a) => setAdding(a)} />}
          {TABLE_TABS.includes(tab) && (
            <>
              {s.by_flag.length > 0 && <div className="chips" style={{ marginBottom: 10 }}>
                <button className={`chip ${flag === "" ? "on" : ""}`} onClick={() => setFlag("")}>All reasons</button>
                {s.by_flag.map((f: any) => <button key={f.flag} title={f.text} className={`chip ${flag === f.flag ? "on" : ""}`} onClick={() => setFlag(flag === f.flag ? "" : f.flag)}>
                  {f.flag.replace(/_/g, " ").toLowerCase()} <b>{n0(f.n)}</b></button>)}
              </div>}
              <div className="toolbar">
                <label className="f">Search<input type="search" value={qIn} onChange={(e) => setQIn(e.target.value)} placeholder="Account, name or meter" /></label>
                <span className="spacer" />
                {sel.size > 0 && <>
                  <span className="muted">{sel.size} selected</span>
                  <button disabled={busy} onClick={() => bulk("ACCEPT")}>Approve as read</button>
                  <button className="secondary" disabled={busy} onClick={() => bulk("ESTIMATE")}>Bill on estimate</button>
                  <button className="secondary" disabled={busy} onClick={() => bulk("REREAD")}>Send for re-read</button>
                </>}
              </div>
              <ErrorBox error={rows.error} />
              <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table className="rows">
                <thead><tr>
                  <th><input type="checkbox" checked={list.length > 0 && sel.size === list.length} onChange={(e) => setSel(e.target.checked ? new Set(list.map((r) => r.id)) : new Set())} /></th>
                  <Th k="acc_no" s={srt} className="l">Account</Th><Th k="route" s={srt} className="l">Route</Th><Th k="prev_rdg" s={srt}>Previous</Th><Th k="cur_rdg" s={srt}>Current</Th>
                  <Th k="consumption" s={srt}>Units m³</Th><Th k="expected" s={srt}>Average m³</Th><th>Range</th><Th k="risk_score" s={srt}>Risk</Th><th className="l">Why</th>
                  <Th k="status" s={srt} className="l">Status</Th><th className="l">Evidence</th><Th k="reader" s={srt} className="l">Reader</Th><th></th></tr></thead>
                <tbody>
                  {rows.loading && !list.length ? <tr><td colSpan={14}><Loading /></td></tr> : !list.length ? <tr><td colSpan={14} className="empty">Nothing here.</td></tr> :
                    srt.sorted.map((r: any) => (
                      <tr key={r.id} className={`clickable st-${(GROUP_OF[r.status] ?? "").toLowerCase()} ${sel.has(r.id) ? "selected" : ""}`} onClick={() => setOpen(r.id)}>
                        <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={sel.has(r.id)} onChange={(e) => { const n = new Set(sel); e.target.checked ? n.add(r.id) : n.delete(r.id); setSel(n); }} /></td>
                        <td className="l"><span className="mono">{r.acc_no}</span><div className="cell-sub">{r.name}</div></td><td className="l">{r.route}<div className="cell-sub">{r.zone}</div></td>
                        <td>{n0(r.prev_rdg)}</td><td>{r.cur_rdg === null ? <span className="muted">{(r.exception_code ?? "").replace(/_/g, " ").toLowerCase() || "–"}</span> : n0(r.cur_rdg)}</td>
                        <td><b>{r.status === "ESTIMATE" || r.status === "SERVICE" ? <span title="billed on average">≈ {n0(r.billed_m3)}</span> : n0(r.consumption)}</b></td><td>{n2(r.expected)}</td>
                        <td className="muted">{r.low_limit !== null ? <MiniRange low={r.low_limit} high={r.high_limit} v={r.consumption} /> : "–"}</td>
                        <td><Risk score={r.risk_score} level={r.status === "FLAGGED" ? r.level : 0} due={r.status === "FLAGGED" ? r.sla_due : null} /></td>
                        <td className="l"><Why r={r} codes={s.failure_codes} />{r.bill_type === "FINAL" && <span className="badge bad" style={{ marginLeft: 4 }}>final</span>}</td>
                        <td className="l"><ReadingStatus s={r.status} />{r.job && <div className="small-note">{lower(r.job.split(":")[0])} {lower(r.job.split(":")[1])}</div>}</td>
                        <td className="l"><Evidence r={r} /></td>
                        <td className="l small-note">{r.reader}<br />{r.source?.toLowerCase()}</td>
                        <td className="row-quick" onClick={(e) => e.stopPropagation()}>{r.status === "FLAGGED" && cyc?.status !== "BILLED" && <>
                          <button className="icon-btn" title={`Bill as read (${n0(r.consumption)} m³)`} disabled={busy || r.consumption === null || r.consumption < 0} onClick={() => quick(r.id, "ACCEPT")}><Icon name="check" size={15} /></button>
                          <button className="icon-btn" title="Bill on average" disabled={busy} onClick={() => quick(r.id, "ESTIMATE")}>≈</button>
                          <button className="icon-btn" title="Send for re-reading / inspection" disabled={busy} onClick={() => quick(r.id, "REREAD")}>↺</button></>}</td>
                      </tr>))}
                </tbody></table></div>
                {list.length >= 500 && <div className="small-note" style={{ padding: 10 }}>Showing the first 500 — narrow with a reason, route or search.</div>}
              </div>
            </>
          )}

          {tab === "routes" && <RouteTasks routes={s.routes} place={place} onOpenList={(rt) => { setRoute(rt); setTab("all"); }}
            onDialog={(r, mode) => setRouteDlg({ r, mode })} />}

          {tab === "svc" && <ServiceQueue rows={services.data} reload={services.reload} error={services.error} />}
        </>
      )}
      {routeDlg && period && <RouteDialog period={period} r={routeDlg.r} mode={routeDlg.mode} tick={tick} billed={cyc?.status === "BILLED"}
        onClose={() => setRouteDlg(null)} onOpenReading={(id) => setOpen(id)} onRead={(acc) => setAdding(acc)} onChanged={reload} />}
      {open !== null && <ReadingDetail id={open} onClose={() => { setOpen(null); if (routeDlg) reload(); }} onDone={() => { setOpen(null); reload(); }} billed={cyc?.status === "BILLED"}
        onReenter={(acc) => { setOpen(null); setAdding(acc); }} />}
      {imported && <Modal onClose={() => setImported(null)} title={`Import: ${imported.file}`}>
        <p>{imported.kind}: <b>{n0(imported.readings ?? 0)}</b> reading(s) · <b>{n0(imported.flagged ?? 0)}</b> flagged · <b>{n0(imported.located ?? 0)}</b> meter position(s) ·
          <b> {n0(imported.tickets ?? 0)}</b> CRM ticket(s) · {n0(imported.skipped ?? 0)} skipped (cancelled / empty)</p>
        {imported.resolved?.length > 0 && <details style={{ marginBottom: 8 }}><summary>{n0(imported.duplicates ?? imported.resolved.length)} repeated row(s) settled — the invoiced row, else the one pending approval, was used; cancelled rows left out</summary>
          <div style={{ maxHeight: 200, overflow: "auto", fontSize: 12.5, marginTop: 4 }}>{imported.resolved.map((e: string, i: number) => <div key={i}>{e}</div>)}</div></details>}
        {imported.error_count ? <><p>{n0(imported.error_count)} row(s) need attention{imported.error_count > (imported.errors ?? []).length ? ` (first ${imported.errors.length} shown)` : ""}:</p>
          <div style={{ maxHeight: 320, overflow: "auto", fontSize: 12.5 }}>{(imported.errors ?? []).map((e: string, i: number) => <div key={i}>{e}</div>)}</div></> : <p className="muted">No problem rows.</p>}
      </Modal>}
      {adding !== null && period && <ManualReading period={period} exceptions={s?.exceptions ?? {}} initialAcc={adding || undefined} onClose={() => setAdding(null)} onSaved={reload} />}
    </>
  );
}

function Why({ r, codes }: { r: any; codes: Record<string, string> }) {
  if (r.exception_code) return <span className="fail-code" title="read-failure code (could not read)">{codes?.[r.exception_code] ?? lower(r.exception_code)}</span>;
  const hits: any[] = r.rule_hits ?? [];
  if (!hits.length) return <span className="muted">–</span>;
  return <span className="why">{hits.slice(0, 3).map((h) => <span key={h.rule} className={`rule ${h.kind === "BLOCK" ? "block" : ""}`} title={`${h.label}: ${h.detail} (+${h.points})`}>{lower(h.rule)}</span>)}{hits.length > 3 && <small>+{hits.length - 3}</small>}</span>;
}

function Evidence({ r }: { r: any }) {
  return <span className="evidence">
    <span title={r.photo ? "photo of the register" : "no photo"} className={r.photo ? "ok" : "no"}>📷</span>
    <span title={r.gps_distance !== null && r.gps_distance !== undefined ? `${r.gps_distance} m from the meter` : r.latitude ? "GPS captured" : "no GPS"} className={r.gps_distance > 30 ? "no" : r.latitude ? "ok" : "no"}>⌖{r.gps_distance !== null && r.gps_distance !== undefined ? <small>{r.gps_distance}m</small> : null}</span>
    {r.scanned_serial && <span title={`serial scanned: ${r.scanned_serial}`} className="ok">▥</span>}
  </span>;
}

/** v4.12: bill everything in the current view on the account's average (pending readings, or meters not read yet). */
function BulkAverage({ period, body, notRead, pending, onDone }: { period: string; body: Record<string, string>; notRead: boolean; pending: number; onDone: () => void }) {
  const notify = useNotify();
  const [ask, setAsk] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const what = notRead ? "meter(s) not read yet" : "reading(s) waiting for a decision";
  const run = async () => {
    setBusy(true);
    try {
      const r = await post("/cis/readings/estimate-all", { period, ...body, note });
      notify({ tone: r.skipped_count ? "warning" : "success", title: `${n0(r.decided)} billed on average`,
        text: r.skipped_count ? `${n0(r.skipped_count)} skipped — ${r.skipped[0]?.reason ?? ""}` : (r.left_as_read ? `${n0(r.left_as_read)} reading(s) that passed stay as read` : "") });
      setAsk(false); setNote(""); onDone();
    } catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); }
    setBusy(false);
  };
  if (!ask) return <div className="toolbar" style={{ marginBottom: 8 }}><span className="spacer" />
    <button className="secondary" disabled={!pending} onClick={() => setAsk(true)}>Bill all on average ({n0(pending)}{pending >= 500 ? "+" : ""})</button></div>;
  return <div className="callout warn" style={{ marginBottom: 8, display: "flex", gap: 8, alignItems: "end", flexWrap: "wrap" }}>
    <div style={{ flex: "1 1 260px" }}>Bill <b>all {what}</b> matching the filters above on each account's average{notRead ? "" : " (readings that passed stay as read; each is checked against your approval level)"}?</div>
    <label className="f" style={{ flex: "1 1 220px" }}>Note<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. readings could not be verified before the bill run" /></label>
    <button disabled={busy} onClick={run}>{busy ? "Working…" : "Yes, bill on average"}</button>
    <button className="ghost" disabled={busy} onClick={() => setAsk(false)}>Cancel</button>
  </div>;
}

/** Scheme → zone → route → exemption, built from this month's readings (only values with readings, with counts; each list narrows the next). */
function ReadingFilters({ f, place, set, notRead }: { f: any; place: Record<string, string>; set: (k: string, v: string) => void; notRead: boolean }) {
  const opt = (xs: any[] | undefined, cur: string) => {
    const list = xs ?? [];
    return <>{cur && !list.some((x) => x.value === cur) && <option value={cur}>{cur} (0)</option>}
      {list.map((x) => <option key={x.value} value={x.value}>{x.value} ({n0(x.n)})</option>)}</>;
  };
  const groups = Array.from(new Set<string>((f?.exemptions ?? []).map((e: any) => e.group)));
  const any = Object.values(place).some(Boolean);
  return <div className="toolbar" style={{ marginBottom: 8 }}>
    <label className="f">Scheme<select value={place.scheme} onChange={(e) => set("scheme", e.target.value)}><option value="">All schemes</option>{opt(f?.schemes, place.scheme)}</select></label>
    <label className="f">Zone<select value={place.zone} onChange={(e) => set("zone", e.target.value)}><option value="">All zones</option>{opt(f?.zones, place.zone)}</select></label>
    <label className="f">Route<select value={place.route} onChange={(e) => set("route", e.target.value)}><option value="">All routes</option>{opt(f?.routes, place.route)}</select></label>
    {!notRead && <label className="f">Exemption<select value={place.exemption} onChange={(e) => set("exemption", e.target.value)}><option value="">All</option>
      {place.exemption && !(f?.exemptions ?? []).some((x: any) => x.value === place.exemption) && <option value={place.exemption}>{place.exemption.replace(/^EXT:/, "")} (0)</option>}
      {groups.map((g) => <optgroup key={g} label={g}>{(f?.exemptions ?? []).filter((x: any) => x.group === g).map((x: any) =>
        <option key={x.value} value={x.value}>{x.label} ({n0(x.n)})</option>)}</optgroup>)}</select></label>}
    {any && <button className="ghost small" onClick={() => set("*", "")}>Clear filters</button>}
    {notRead && <span className="small-note">Exemption does not apply to meters with no reading yet.</span>}
  </div>;
}

function NotRead({ rows, loading, q, setQ, onRead }: { rows: any[] | null; loading: boolean; q: string; setQ: (v: string) => void; onRead: (acc: string) => void }) {
  return <>
    <div className="toolbar"><label className="f">Search<input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Account, name or meter" /></label>
      <span className="small-note">Still unread at cycle close → billed on the estimate policy (average, category default; new connections carried forward).</span></div>
    <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table><thead><tr><th className="l">Account</th><th className="l">Zone / route</th><th className="l">Meter</th><th className="l">Source</th><th>Last reading</th><th className="l">On</th><th /></tr></thead>
      <tbody>{loading && !rows ? <tr><td colSpan={7}><Loading /></td></tr> : (rows ?? []).map((a) => <tr key={a.acc_no}><td className="l"><span className="mono">{a.acc_no}</span><div className="cell-sub">{a.name}</div></td>
        <td className="l">{a.zone} / {a.route}</td><td className="l mono">{a.meter_no ?? "–"}</td><td className="l small-note">{lower(a.read_source)}</td><td>{n0(a.last_reading)}</td><td className="l small-note">{a.last_reading_date ?? "–"}</td>
        <td><button className="ghost small" onClick={() => onRead(a.acc_no)}>Enter reading</button></td></tr>)}</tbody></table></div>
      {(rows?.length ?? 0) >= 500 && <div className="small-note" style={{ padding: 10 }}>First 500 shown — narrow with search.</div>}</div>
  </>;
}

function MiniRange({ low, high, v }: { low: number; high: number; v: number | null }) {
  const top = Math.max(Number(high) * 1.6, Number(v ?? 0) * 1.1, 1), pc = (x: number) => `${Math.min(100, Math.max(0, x / top * 100))}%`;
  const inside = v != null && v >= low && v <= high;
  return <span className="mini-range" title={`${n0(low)}–${n0(high)} m³`}><span className="b" style={{ left: pc(low), width: `calc(${pc(high)} - ${pc(low)})` }} />{v != null && <span className={`d ${inside ? "in" : "out"}`} style={{ left: pc(v) }} />}</span>;
}

function ReadingDetail({ id, onClose, onDone, billed, onReenter }: { id: number; onClose: () => void; onDone: () => void; billed: boolean; onReenter: (acc: string) => void }) {
  const notify = useNotify();
  const { can } = useAuth();
  const d = useApi<any>(`/cis/readings/${id}`, [id]);
  const st = useApi<any>("/cis/status");
  const [note, setNote] = useState("");
  const [corr, setCorr] = useState("");
  const [holdUntil, setHoldUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [prevNew, setPrevNew] = useState("");
  const [prevWhy, setPrevWhy] = useState("");
  const x = d.data?.reading;
  const fixPrev = async () => {
    setBusy(true);
    try { const r = await post(`/cis/readings/${id}/previous`, { prev_rdg: Number(prevNew), reason: prevWhy });
      notify({ tone: r.status === "OK" ? "success" : "warning", title: `Previous reading corrected: ${n0(r.consumption)} m³`, text: r.status === "OK" ? "Screened again and passed." : `Screened again: still waiting (${(r.flags ?? []).join(", ").toLowerCase()}).` });
      setPrevNew(""); setPrevWhy(""); d.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  const act = async (action: string) => {
    setBusy(true);
    try { await post(`/cis/readings/${id}/decide`, { action, note, corrected: action === "CORRECT" ? Number(corr) : undefined, hold_until: action === "HOLD" ? holdUntil || undefined : undefined }); notify({ tone: "success", title: "Decision saved" }); onDone(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
    setBusy(false);
  };
  return (
    <Modal wide onClose={onClose} title={x ? <>{x.acc_no} · {x.name} <span style={{ marginLeft: 8 }}><ReadingStatus s={x.status} /></span>{x.bill_type === "FINAL" && <span className="badge bad" style={{ marginLeft: 6 }}>final reading</span>}</> : "Reading"}>
      <ErrorBox error={d.error} />
      {!x ? <Loading /> : (
        <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.6fr) minmax(0,1fr)", gap: 16 }}>
          <div>
            <div className="grid g4" style={{ marginBottom: 10 }}>
              <Stat label="Previous → current" value={<>{n0(x.prev_rdg)} → {x.cur_rdg === null ? "–" : n0(x.cur_rdg)}</>} hint={x.exception_code ? `Reader: ${x.exception_code.replace(/_/g, " ").toLowerCase()}` : `meter ${x.meter_no ?? "–"}`} />
              <Stat label="Used this month" value={`${n0(x.consumption)} m³`} tone={x.status === "FLAGGED" ? "bad" : undefined} />
              <Stat label="Expected (moving avg)" value={`${n2(x.expected)} m³`} hint={x.basis_n >= 3 ? `last ${x.basis_n} actual readings` : "new account: category norm"} />
              <Stat label="Bill on average" value={`${n2(d.data.estimate)} m³`} hint={`range ${n0(x.low_limit)}–${n0(x.high_limit)} m³`} />
            </div>
            {x.consumption != null && x.low_limit != null && <div className="card" style={{ margin: "0 0 10px" }}><RangeBar low={Number(x.low_limit)} high={Number(x.high_limit)} value={Number(x.consumption)} expected={x.expected} /></div>}
            {x.status === "CANCELLED" && <div className="callout bad" style={{ marginBottom: 10 }}>Cancelled by {x.cancelled_by} · {dateTime(x.cancelled_at)} — {x.cancel_reason}</div>}
            {(d.data.rule_hits.length > 0 || x.exception_code) && <div className="risk-card">
              <div className="risk-head"><Risk score={x.risk_score} level={x.status === "FLAGGED" ? x.level : 0} due={x.status === "FLAGGED" ? x.sla_due : null} />
                <div><b>{x.level >= 4 ? "Blocked until corrected, re-read or verified" : x.status === "FLAGGED" ? `Needs a level ${Math.min(x.level, 3)} approver` : "Screening"}</b>
                  <div className="small-note">{x.impact_kes !== null ? `Bill impact KES ${n0(x.impact_kes)} vs the average · ` : ""}{x.status === "FLAGGED" && x.sla_due ? slaLeft(x.sla_due) : ""}{d.data.effective_level > x.level ? " · escalated" : ""}
                    {x.months_spanned > 1 ? ` · covers ${x.months_spanned} months (estimates in between): compared per 30 days` : ""}</div></div></div>
              {x.exception_code && <div className="fail-code" style={{ margin: "6px 0" }}>Could not read: {d.data.failure_codes?.[x.exception_code] ?? lower(x.exception_code)}</div>}
              <table className="mini"><tbody>{d.data.rule_hits.map((h: any) => <tr key={h.rule}><td className="l"><span className={`rule ${h.kind === "BLOCK" ? "block" : ""}`}>{lower(h.rule)}</span></td>
                <td className="l small-note">{h.label}: {h.detail}</td><td><b>+{h.points}</b></td></tr>)}</tbody></table>
              <div className="small-note">Average basis: {x.basis_n >= 3 ? `last ${x.basis_n} actual readings, per 30 days` : "category norm (new account)"}</div></div>}
            <div className="card" style={{ margin: 0 }}>
              <b>Consumption history</b>
              <ConsumptionChart history={d.data.history} rules={st.data?.rules} current={{ period: x.period, m3: x.consumption, low: x.low_limit, high: x.high_limit }} />
            </div>
            {!billed && !["SUPERSEDED", "CANCELLED"].includes(x.status) && (
              <div style={{ display: "flex", gap: 8, margin: "12px 0 0", justifyContent: "flex-end" }}>
                {can("cis_readings", "add") && <button className="secondary small" onClick={() => onReenter(x.acc_no)}><Icon name="edit" size={14} /> Enter a new reading</button>}
                {can("cis_readings", "approve") && <button className="danger secondary small" onClick={async () => {
                  const why = window.prompt("Why cancel this reading? (the account will have no reading this month until a new one is entered)"); if (!why) return;
                  try { await post(`/cis/readings/${id}/withdraw`, { reason: why }); notify({ tone: "success", title: "Reading cancelled" }); onDone(); } catch (e: any) { notify({ tone: "error", title: "Not cancelled", text: e.message }); }
                }}>Cancel reading</button>}
              </div>)}
            {!billed && x.cur_rdg !== null && ["FLAGGED", "OK", "HELD", "REREAD"].includes(x.status) && (
              <div className={`card ${(x.flags ?? []).includes("NEGATIVE") ? "callout bad" : ""}`} style={{ margin: "12px 0 0" }}>
                <b>Correct the previous reading</b> <span className="small-note">— {(x.flags ?? []).includes("NEGATIVE") ? "blocked as negative: if the previous on record is wrong, enter the right one. " : ""}Changes this month's reading only (history and earlier months stay as they are); it is screened again.</span>
                <div style={{ display: "flex", gap: 8, alignItems: "end", marginTop: 8, flexWrap: "wrap" }}>
                  <label className="f">Previous reading (now {n0(x.prev_rdg)})<input type="number" min={0} value={prevNew} onChange={(e) => setPrevNew(e.target.value)} style={{ width: 140 }} /></label>
                  <label className="f" style={{ flex: 1, minWidth: 200 }}>Reason<input value={prevWhy} onChange={(e) => setPrevWhy(e.target.value)} placeholder="e.g. last month's reading was keyed wrongly; meter changed" /></label>
                  <button className="secondary" disabled={busy || prevNew === "" || !prevWhy.trim()} onClick={fixPrev}>
                    Save previous{prevNew !== "" ? ` (${n0(Number(x.cur_rdg) - Number(prevNew))} m³)` : ""}</button>
                </div>
              </div>)}
            {!billed && !["SUPERSEDED", "CANCELLED", "CARRIED"].includes(x.status) && (
              <div className="card" style={{ margin: "12px 0 0" }}>
                <b>Decision</b> <span className="small-note">— the reader cannot decide their own reading; corrections keep the original on record</span>
                <label className="f" style={{ marginTop: 8 }}>Reason / note (required to correct, hold or reject)<input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. confirmed leak repaired; customer filled tank" /></label>
                <div className="row-actions" style={{ marginTop: 10, flexWrap: "wrap", display: "flex", gap: 8 }}>
                  <button disabled={busy || x.consumption === null || x.consumption < 0 || x.level >= 4} onClick={() => act("ACCEPT")}><Icon name="check" size={15} /> Approve as read ({n0(x.consumption)} m³)</button>
                  <button className="secondary" disabled={busy} onClick={() => act("ESTIMATE")}>Bill on estimate ({n2(d.data.estimate)} m³)</button>
                  <button className="secondary" disabled={busy} onClick={() => act("REREAD")}>Send for re-read</button>
                  <button className="secondary" disabled={busy} onClick={() => act("VERIFY")}>Ground verification</button>
                  <button className="secondary" disabled={busy} onClick={() => act("SERVICE")}>Service meter & estimate</button>
                </div>
                <div style={{ display: "flex", gap: 8, alignItems: "end", marginTop: 10, flexWrap: "wrap" }}>
                  <label className="f">Approve with correction: reading<input type="number" value={corr} onChange={(e) => setCorr(e.target.value)} style={{ width: 130 }} /></label>
                  <button className="secondary" disabled={busy || corr === "" || !note.trim()} onClick={() => act("CORRECT")}>Save correction</button>
                  <label className="f">Hold until<input type="date" value={holdUntil} onChange={(e) => setHoldUntil(e.target.value)} /></label>
                  <button className="secondary" disabled={busy || !note.trim()} onClick={() => act("HOLD")}>Hold (not billed this run)</button>
                  <button className="danger secondary" disabled={busy || !note.trim()} onClick={() => act("REJECT")}>Reject</button>
                </div>
              </div>
            )}
            {d.data.corrections.length > 0 && <div className="card" style={{ margin: "12px 0 0" }}><b>Corrections (originals kept)</b>
              <ul className="trail">{d.data.corrections.map((v: any) => <li key={v.id}>{n0(v.old_rdg)} → <b>{n0(v.new_rdg)}</b> by {v.by_user} · {dateTime(v.at)} — {v.reason}</li>)}</ul></div>}
            {d.data.jobs.length > 0 && <div className="card" style={{ margin: "12px 0 0" }}><b>Re-reads & verifications</b>
              <ul className="trail">{d.data.jobs.map((j: any) => <li key={j.id}>{j.kind === "REREAD" ? "Re-read" : "Verification"} #{j.id} · {lower(j.status)}{j.outcome ? ` · ${lower(j.outcome)}` : ""} · {j.assigned_to ?? "unassigned"}{j.ticket_ref ? ` · CRM ${j.ticket_ref}` : ""}</li>)}</ul>
              <Link to="/cis/field-jobs" className="small-note">Open the jobs →</Link></div>}
          </div>
          <div>
            {x.photo ? <a href={`/api/cis/photos/${x.photo}`} target="_blank" rel="noreferrer"><img src={`/api/cis/photos/${x.photo}`} alt="Meter photo" style={{ width: "100%", borderRadius: 8, border: "1px solid var(--line)" }} /></a>
              : <div className="muted small-note" style={{ marginBottom: 8 }}>No meter photo with this reading.</div>}
            <div style={{ marginTop: 8 }}><MapBox lat={x.latitude ?? x.acc_lat} lon={x.longitude ?? x.acc_lon} height={180} /></div>
            <div className="small-note" style={{ marginTop: 8 }}>
              Read {x.rdg_date} by {x.reader ?? "–"} ({x.source?.toLowerCase()}){x.gps_accuracy ? ` · GPS ±${n0(x.gps_accuracy)} m` : ""}{x.gps_distance !== null && x.gps_distance !== undefined ? ` · ${x.gps_distance} m from the meter${x.gps_reason ? ` (${x.gps_reason})` : ""}` : ""}{x.reader_confirmed ? " · reader confirmed after the recheck prompt" : ""}<br />
              {x.ocr_value !== null && x.ocr_value !== undefined ? <>Photo OCR: {x.ocr_value} · </> : null}{x.scanned_serial ? <>Serial scanned: {x.scanned_serial} · </> : null}{x.device ? <>Device: {x.device} · </> : null}{(x.observations ?? []).length ? <>Observed: {x.observations.map(lower).join(", ")}<br /></> : null}
              {x.category} · {x.service?.replace(/_/g, " ").toLowerCase()} · {x.zone} / {x.route} · <Link to={`/cis/accounts/${x.acc_no}`}>open account</Link>
            </div>
            {d.data.photos.length > 1 && <><h3 style={{ marginBottom: 4 }}>Past readings with photos</h3>
              <div className="photo-strip">{d.data.photos.slice(0, 8).map((p: any) => <a key={p.photo} href={`/api/cis/photos/${p.photo}`} target="_blank" rel="noreferrer" title={`${p.period}: ${p.cur_rdg ?? ""} (${p.reader ?? ""})`}>
                <img src={`/api/cis/photos/${p.photo}`} alt="" /><small>{String(p.period).slice(0, 7)} · {p.cur_rdg ?? "–"}</small></a>)}</div></>}
            <h3 style={{ marginBottom: 4 }}>Trail</h3>
            <ul className="trail">{d.data.trail.map((t: any) => <li key={t.id}><b>{t.action.toLowerCase()}</b> by {t.by_user ?? "–"} · {dateTime(t.at)}{t.detail?.note ? ` — ${t.detail.note}` : ""}</li>)}</ul>
            {d.data.versions.length > 1 && <><h3 style={{ marginBottom: 4 }}>Earlier readings this month</h3>
              <ul className="trail">{d.data.versions.slice(1).map((v: any) => <li key={v.id}>{v.cur_rdg ?? v.exception_code} · {v.reader} · {dateTime(v.received_at)}</li>)}</ul></>}
          </div>
        </div>
      )}
    </Modal>
  );
}

function ServiceQueue({ rows, reload, error }: { rows: any[] | null; reload: () => void; error: string | null }) {
  const notify = useNotify();
  const set = async (id: number, status: string, extra: any = {}) => {
    try { await post(`/cis/services/${id}`, { status, ...extra }); reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not saved", text: e.message }); }
  };
  const techs = useApi<any[]>("/cis/meters/technicians");   // active, unexpired technicians only
  const [pick, setPick] = useState<{ r: any; user: string } | null>(null);
  const byReason = useMemo(() => { const m: Record<string, number> = {}; (rows ?? []).forEach((r) => { m[r.reason] = (m[r.reason] ?? 0) + 1; }); return m; }, [rows]);
  return (
    <>
      <p className="small-note">Meters reported as not visible, covered, misty, stuck, broken and the like. They are billed on average until serviced; after servicing the meter is read again and billed on what was found. A meter that cannot be repaired is marked for replacement.</p>
      <div className="chips" style={{ marginBottom: 10 }}>{Object.entries(byReason).map(([k, v]) => <span key={k} className="chip">{k.replace(/_/g, " ").toLowerCase()} <b>{v}</b></span>)}</div>
      <ErrorBox error={error} />
      <div className="card" style={{ padding: 0 }}><div className="tbl-wrap"><table>
        <thead><tr><th className="l">Account</th><th className="l">Name</th><th className="l">Route</th><th className="l">Reason</th><th className="l">Queued</th><th className="l">Status</th><th className="l">Assigned to</th><th></th></tr></thead>
        <tbody>{!rows ? <tr><td colSpan={8}><Loading /></td></tr> : !rows.length ? <tr><td colSpan={8} className="muted">No meters waiting for servicing.</td></tr> : rows.map((r) => (
          <tr key={r.id}><td className="l mono"><Link to={`/cis/accounts/${r.acc_no}`}>{r.acc_no}</Link></td><td className="l">{r.name}</td><td className="l">{r.zone} / {r.route}</td>
            <td className="l">{r.reason.replace(/_/g, " ").toLowerCase()}</td><td className="l small-note">{dateTime(r.created_at)}<br />{r.created_by} · {r.source?.toLowerCase()}</td>
            <td className="l"><Status s={r.status} /></td><td className="l">{r.assigned_to ?? "–"}</td>
            <td style={{ whiteSpace: "nowrap" }}>
              {r.latitude && <a className="ghost small" href={`https://www.google.com/maps/dir/?api=1&destination=${r.latitude},${r.longitude}`} target="_blank" rel="noreferrer">Directions</a>}{" "}
              <button className="ghost small" onClick={() => setPick({ r, user: r.assigned_to ?? "" })}>Assign</button>
              <button className="ghost small" onClick={() => { const o = window.prompt("What was done? (the meter will be read again for billing)"); if (o !== null) set(r.id, "DONE", { outcome: o }); }}>Serviced</button>
              <button className="ghost small" onClick={() => { const o = window.prompt("Why can the meter not be repaired?"); if (o) set(r.id, "REPLACE", { outcome: o }); }}>Needs replacement</button>
            </td></tr>))}</tbody>
      </table></div></div>
      {pick && <Modal title={`Assign meter servicing · ${pick.r.acc_no}`} onClose={() => setPick(null)}>
        <ErrorBox error={techs.error} />
        {!techs.data ? <Loading /> : <label className="f">Technician<select value={pick.user} autoFocus onChange={(e) => setPick({ ...pick, user: e.target.value })}>
          <option value="">Choose…</option>
          {techs.data.map((u) => <option key={u.username} value={u.username}>{u.full_name} ({u.username} · {u.profile})</option>)}
          {pick.r.assigned_to && !techs.data.some((u) => u.username.toLowerCase() === pick.r.assigned_to.toLowerCase()) && <option value={pick.r.assigned_to} disabled>{pick.r.assigned_to} (no longer active)</option>}
        </select></label>}
        <p className="small-note">Only active technicians are listed. {pick.r.zone} / {pick.r.route} · {pick.r.reason.replace(/_/g, " ").toLowerCase()}</p>
        <div className="modal-actions"><button className="ghost" onClick={() => setPick(null)}>Cancel</button>
          <button disabled={!pick.user || pick.user === (pick.r.assigned_to ?? "")} onClick={async () => { await set(pick.r.id, "ASSIGNED", { assigned_to: pick.user }); setPick(null); }}>Assign</button></div>
      </Modal>}
    </>
  );
}
