import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { download, post, qs } from "../api";
import { Icon } from "../icons";
import { ErrorBox, Loading, PageHeader, Stat, Tabs, useApi } from "../components/ui";
import ReviewPanel, { BulkReview, flagName } from "../components/ReviewPanel";
import { dateTime, kes, month, monthShort, n0, n2, pct, varClass } from "../format";

const ISSUE = ["WATER_MISMATCH", "SEWER_MISMATCH", "LEVY_MISMATCH", "EXHAUSTER_MISMATCH"];
const GROUPS: [string, string][] = [["status", "Status"], ["read", "Readings"], ["vol", "Volume"], ["water", "Water"],
  ["sewer", "Sewer"], ["levy", "Levy"], ["total", "Total bill"]];

function Check({ ok, cls }: { ok: boolean | null | undefined; cls: string }) {
  return <td className={`${cls} chk`}>{ok === null || ok === undefined ? "" : ok ? <span className="ok-mark">✓</span> : <span className="bad-mark">✗</span>}</td>;
}
// variance as a fraction; null with a value now and nothing last month = new
function vtxt(v: number | null, now?: number | null, then?: number | null) {
  if (v === null || v === undefined) return (now ?? 0) !== 0 && !(then ?? 0) ? "new" : "–";
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v * 100).toFixed(Math.abs(v) < 0.1 ? 1 : 0)}%`;
}
function vcls(v: number | null, now?: number | null, then?: number | null) {
  if (v === null || v === undefined) return (now ?? 0) !== 0 && !(then ?? 0) ? "v-new" : "v-zero";
  const a = Math.abs(v);
  if (a < 0.0005) return "v-zero";
  return `${v > 0 ? "v-up" : "v-down"} ${a >= 0.5 ? "v-big" : a >= 0.1 ? "v-mid" : ""}`;
}

export default function Validation() {
  const { runId } = useParams();
  const nav = useNavigate();
  const runs = useApi<any[]>("/validation/runs");
  const id = runId ?? runs.data?.[0]?.id;
  const run = useApi<any>(id ? `/validation/runs/${id}` : null);
  const [tab, setTab] = useState("overview");
  const [filter, setFilter] = useState<{ flag?: string; zone?: string; note?: string }>({});
  const [busy, setBusy] = useState(false);

  if (runs.error) return <ErrorBox error={runs.error} />;
  if (runs.data && runs.data.length === 0)
    return (<><PageHeader title="Pre-billing checks" sub="Checks on the pre-billing listing before bills go out: missing readings, unusual consumption (m³) and amounts (KES)." />
      <div className="info">No validation yet. Upload a pre-billing listing (billing.csv) on the <Link to="/uploads">Upload data</Link> page.</div></>);
  if (!run.data) return <Loading />;

  const r = run.data;
  const s = r.summary;
  const rerun = async () => {
    setBusy(true);
    try { const x = await post(`/validation/run?period=${r.period}`); runs.reload(); nav(`/validation/${x.id}`); }
    finally { setBusy(false); }
  };
  const drill = (f: typeof filter) => { setFilter(f); setTab("accounts"); };

  return (
    <>
      <PageHeader
        title={`Pre-billing validation · ${month(r.period)}`}
        sub={<>Run #{r.id} · {r.trigger} · {dateTime(r.created_at)} · tariff: <b>{r.params?.tariff?.name ?? "v5 tariff (before tariff versions)"}</b> · compared with posted {month(r.prev_period)}
          {s.use_true_actual_average === false && <> · <span className="badge warn">v3 averaging</span></>}</>}
        actions={<div style={{ display: "flex", gap: 8, alignItems: "end" }}>
          <label className="f">Run
            <select value={id} onChange={(e) => nav(`/validation/${e.target.value}`)}>
              {runs.data?.map((x) => <option key={x.id} value={x.id}>#{x.id} · {month(x.period)} · {x.trigger}</option>)}
            </select>
          </label>
          <button className="secondary" onClick={rerun} disabled={busy}>{busy ? "Running…" : "Re-run"}</button>
          <button onClick={() => download(`/validation/runs/${r.id}/export`)}>Export Excel</button>
        </div>}
      />

      <div className="grid g5" style={{ marginBottom: 18 }}>
        <Stat label="Accounts in listing" value={n0(s.accounts)} hint={`${n0(s.active_accounts)} active`} />
        <Stat label="Water bill matches" value={pct(s.matches.water / s.accounts, 2)} hint={`${n0(s.accounts - s.matches.water)} differ`}
              tone={s.matches.water === s.accounts ? "ok" : "warn"} />
        <Stat label="Sewer bill matches" value={pct(s.matches.sewer / s.accounts, 2)} hint={`${n0(s.accounts - s.matches.sewer)} differ`}
              tone={s.matches.sewer === s.accounts ? "ok" : "warn"} />
        <Stat label="Levy matches" value={pct(s.matches.levy / s.accounts, 2)} hint={`${n0(s.accounts - s.matches.levy)} differ`}
              tone={s.matches.levy === s.accounts ? "ok" : "warn"} />
        <Stat label="Billed vs rules (water+sewer)" tone={Math.abs(s.billed.water + s.billed.sewer - s.computed.water - s.computed.sewer) > 1 ? "warn" : "ok"}
              value={kes(s.billed.water + s.billed.sewer - s.computed.water - s.computed.sewer)}
              hint={`billed ${kes(s.billed.water + s.billed.sewer)}`} />
      </div>

      <Tabs value={tab} onChange={setTab} tabs={[["overview", "Overview"], ["zones", "Zones & variance"], ["exceptions", "Reading exceptions"], ["accounts", "Accounts"]]} />

      {tab === "overview" && <Overview r={r} drill={drill} />}
      {tab === "zones" && <Zones r={r} drill={drill} />}
      {tab === "exceptions" && <Exceptions r={r} />}
      {tab === "accounts" && <Accounts r={r} filter={filter} setFilter={setFilter} />}
    </>
  );
}

function Overview({ r, drill }: { r: any; drill: (f: any) => void }) {
  const s = r.summary;
  const flags = Object.entries(s.flags as Record<string, number>).sort((a, b) => (ISSUE.includes(b[0]) ? 1 : 0) - (ISSUE.includes(a[0]) ? 1 : 0) || b[1] - a[1]);
  return (
    <div className="grid g-overview">
      <div className="card">
        <h2>Exceptions found</h2>
        <table>
          <thead><tr><th className="l">Check</th><th>Accounts</th></tr></thead>
          <tbody>
            {flags.map(([k, v]) => (
              <tr key={k} style={{ cursor: v ? "pointer" : undefined }} onClick={() => v && drill({ flag: k })}>
                <td className="l">
                  <span className={`badge ${ISSUE.includes(k) ? (v ? "bad" : "ok") : v ? "warn" : "ok"}`}>{k.replace(/_/g, " ").toLowerCase()}</span>
                  <span className="muted" style={{ marginLeft: 8 }}>{r.flag_labels[k]}</span>
                </td>
                <td><b>{n0(v)}</b></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2>Billing rules applied</h2>
        <div className="tbl-wrap" style={{ maxHeight: 560 }}>
          <table>
            <thead><tr><th className="l">Rule</th><th>Accounts</th><th>Billed water</th><th>Rules water</th><th>Billed sewer</th><th>Rules sewer</th><th>Mismatches</th></tr></thead>
            <tbody>
              {r.notes.map((n: any) => {
                const mm = n.water_mismatch + n.sewer_mismatch + n.levy_mismatch;
                return (
                  <tr key={n.note} style={{ cursor: "pointer" }} onClick={() => drill({ note: n.note })}>
                    <td className="l">{n.note}</td><td>{n0(n.n)}</td>
                    <td>{n0(n.billed_water)}</td><td>{n0(n.computed_water)}</td>
                    <td>{n0(n.billed_sewer)}</td><td>{n0(n.computed_sewer)}</td>
                    <td className={mm ? "bad-cell" : "ok-cell"}>{n0(mm)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Zones({ r, drill }: { r: any; drill: (f: any) => void }) {
  const z = r.zones as any[];
  const tot = (k: string) => z.reduce((a, x) => a + (x[k] ?? 0), 0);
  const v = (c: number, p: number) => (p ? (c - p) / p : c ? 1 : null);
  return (
    <div className="card">
      <h2>Reading completion and month-on-month variance by zone</h2>
      <div className="muted" style={{ marginBottom: 10 }}>Active water accounts (ON/CONP). Variances compare this pre-billing listing with posted {month(r.prev_period)} for the same accounts. Click a zone to see its accounts.</div>
      <div className="tbl-wrap">
        <table>
          <thead>
            <tr><th className="l">Zone</th><th>Accounts</th><th>Read</th><th>Completion</th><th>Actual</th><th>Estimate</th><th>Average</th>
              <th>Volume prev</th><th>Volume now</th><th>Var</th><th>Water prev</th><th>Water now</th><th>Var</th>
              <th>Sewer prev</th><th>Sewer now</th><th>Var</th><th>Total prev</th><th>Total now</th><th>Var</th><th>Bill issues</th></tr>
          </thead>
          <tbody>
            {z.map((x) => (
              <tr key={x.zone} style={{ cursor: "pointer" }} onClick={() => drill({ zone: x.zone })}>
                <td className="l">{x.zone}</td><td>{n0(x.accounts)}</td><td>{n0(x.read)}</td>
                <td className={x.completion !== null && x.completion < 0.98 ? "var-down-strong" : ""}>{pct(x.completion)}</td>
                <td>{n0(x.actual)}</td><td>{n0(x.estimate)}</td><td>{n0(x.average)}</td>
                <td>{n0(x.prev_volume)}</td><td>{n0(x.volume)}</td><td className={varClass(x.volume_var)}>{pct(x.volume_var)}</td>
                <td>{n0(x.prev_water)}</td><td>{n0(x.water)}</td><td className={varClass(x.water_var)}>{pct(x.water_var)}</td>
                <td>{n0(x.prev_sewer)}</td><td>{n0(x.sewer)}</td><td className={varClass(x.sewer_var)}>{pct(x.sewer_var)}</td>
                <td>{n0(x.prev_total)}</td><td>{n0(x.total)}</td><td className={varClass(x.total_var)}>{pct(x.total_var)}</td>
                <td className={x.bill_issues ? "bad-cell" : ""}>{n0(x.bill_issues)}</td>
              </tr>
            ))}
            <tr className="total">
              <td>Total</td><td>{n0(tot("accounts"))}</td><td>{n0(tot("read"))}</td><td>{pct(tot("read") / tot("accounts"))}</td>
              <td>{n0(tot("actual"))}</td><td>{n0(tot("estimate"))}</td><td>{n0(tot("average"))}</td>
              <td>{n0(tot("prev_volume"))}</td><td>{n0(tot("volume"))}</td><td>{pct(v(tot("volume"), tot("prev_volume")))}</td>
              <td>{n0(tot("prev_water"))}</td><td>{n0(tot("water"))}</td><td>{pct(v(tot("water"), tot("prev_water")))}</td>
              <td>{n0(tot("prev_sewer"))}</td><td>{n0(tot("sewer"))}</td><td>{pct(v(tot("sewer"), tot("prev_sewer")))}</td>
              <td>{n0(tot("prev_total"))}</td><td>{n0(tot("total"))}</td><td>{pct(v(tot("total"), tot("prev_total")))}</td>
              <td>{n0(tot("bill_issues"))}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Exceptions({ r }: { r: any }) {
  const m = r.exceptions;
  const max = Math.max(1, ...m.rows.flatMap((x: any) => x.counts));
  const heat = (n: number) => (n === 0 ? "" : `heat-${Math.min(4, Math.ceil((n / max) * 4))}`);
  const colTot = m.zones.map((_: any, i: number) => m.rows.reduce((a: number, x: any) => a + x.counts[i], 0));
  return (
    <div className="card">
      <h2>ESTIMATE readings by reason and zone</h2>
      <div className="muted" style={{ marginBottom: 10 }}>Active accounts whose reading was estimated, by the meter reader's exempt type.</div>
      <div className="tbl-wrap">
        <table>
          <thead><tr><th className="l">Exempt type</th>{m.zones.map((z: string) => <th key={z}>{z}</th>)}<th>Total</th></tr></thead>
          <tbody>
            {m.rows.map((x: any) => (
              <tr key={x.exempt_type}><td className="l">{x.exempt_type}</td>
                {x.counts.map((n: number, i: number) => <td key={i} className={heat(n)}>{n || ""}</td>)}
                <td><b>{n0(x.total)}</b></td></tr>
            ))}
            <tr className="total"><td>Total</td>{colTot.map((n: number, i: number) => <td key={i}>{n0(n)}</td>)}
              <td>{n0(colTot.reduce((a: number, b: number) => a + b, 0))}</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Accounts({ r, filter, setFilter }: { r: any; filter: any; setFilter: (f: any) => void }) {
  const [q, setQ] = useState("");
  const [qDeb, setQDeb] = useState("");
  const [issues, setIssues] = useState(false);
  const [sort, setSort] = useState<[string, boolean]>(["acc_no", false]);
  const [page, setPage] = useState(1);
  const [review, setReview] = useState("");
  const [pattern, setPattern] = useState("");
  const [sel, setSel] = useState<string[]>([]);
  const [panel, setPanel] = useState<string | null>(null);
  const [bulk, setBulk] = useState<any>(null);
  useEffect(() => { const t = setTimeout(() => setQDeb(q), 350); return () => clearTimeout(t); }, [q]);
  useEffect(() => { setPage(1); setSel([]); }, [filter, qDeb, issues, sort, review, pattern]);
  const path = `/validation/runs/${r.id}/results?` + qs({ ...filter, q: qDeb, issues_only: issues, sort: sort[0], desc: sort[1], page, size: 50, review, pattern });
  const res = useApi<any>(path);
  const counts = useApi<any>(`/validation/runs/${r.id}/reviews/counts`);
  const refresh = () => { res.reload(); counts.reload(); setSel([]); };
  const flags = r.summary.flags as Record<string, number>;
  const C = counts.data;
  const PAT: Record<string, [string, string]> = { METER_RESET: ["meter reset to 0", "Meter replaced / reading restarted from 0"],
    METER_ROLLOVER: ["meter rolled over", "Meter rolled over"], NEGATIVE_VOLUME: ["negative volume in listing", "Billing system figure wrong (volume corrected here)"] };
  const th = (k: string, label: string, cls = "") => (
    <th className={`sortable ${cls}`} onClick={() => setSort([k, sort[0] === k ? !sort[1] : true])}>
      {label}{sort[0] === k ? (sort[1] ? " ▼" : " ▲") : ""}</th>
  );
  const diff = (a: any, b: any) => Math.abs((a ?? 0) - (b ?? 0)) >= 1;
  const [hidden, setHidden] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem("valHidden") ?? "[]"); } catch { return []; } });
  useEffect(() => { try { localStorage.setItem("valHidden", JSON.stringify(hidden)); } catch { /* ignore */ } }, [hidden]);
  const show = (g: string) => !hidden.includes(g);
  const cur = monthShort(r.period), prev = r.prev_period ? monthShort(r.prev_period) : "Last month";

  return (
    <div className="card">
      <div className="toolbar">
        <label className="f">Search<input type="search" placeholder="Account, name or meter" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <label className="f">Zone
          <select value={filter.zone ?? ""} onChange={(e) => setFilter({ ...filter, zone: e.target.value || undefined })}>
            <option value="">All zones</option>
            {r.zone_list.map((z: string) => <option key={z}>{z}</option>)}
          </select>
        </label>
        <label className="f">Billing rule
          <select value={filter.note ?? ""} onChange={(e) => setFilter({ ...filter, note: e.target.value || undefined })}>
            <option value="">All rules</option>
            {r.notes.map((n: any) => <option key={n.note}>{n.note}</option>)}
          </select>
        </label>
        <label className="f">Review
          <select value={review} onChange={(e) => setReview(e.target.value)}>
            <option value="">All accounts</option>
            <option value="open">Open flags{C ? ` (${n0(C.accounts.open_accounts)})` : ""}</option>
            <option value="reconciled">Reconciled{C ? ` (${n0(C.accounts.reconciled_accounts)})` : ""}</option>
            <option value="to_fix">To be corrected{C ? ` (${n0(C.accounts.to_fix_accounts)})` : ""}</option>
          </select>
        </label>
        <label className="f" style={{ flexDirection: "row", alignItems: "center", gap: 6, paddingBottom: 8 }}>
          <input type="checkbox" checked={issues} onChange={(e) => setIssues(e.target.checked)} /> Bill discrepancies only
        </label>
        <div className="spacer" />
        {(filter.flag || filter.zone || filter.note || review || pattern) && <button className="ghost" onClick={() => { setFilter({}); setReview(""); setPattern(""); }}>Clear filters</button>}
      </div>
      <div className="chips" style={{ marginBottom: 12 }}>
        {Object.entries(C?.flags ?? Object.fromEntries(Object.entries(flags).map(([k, v]) => [k, { total: v, open: v, reconciled: 0, to_fix: 0 }])))
          .filter(([, v]: any) => v.total > 0).map(([k, v]: any) => (
          <span key={k} className={`chip ${filter.flag === k ? "on" : ""} ${ISSUE.includes(k) && v.open ? "issue" : ""}`}
                title={`${v.total} flagged: ${v.open} open, ${v.reconciled} reconciled, ${v.to_fix} to be corrected`}
                onClick={() => setFilter({ ...filter, flag: filter.flag === k ? undefined : k })}>
            {flagName(k)}<b>{n0(v.open)}</b>{v.reconciled > 0 && <span className="chip-ok">✓{n0(v.reconciled)}</span>}{v.to_fix > 0 && <span className="chip-fix">⚑{n0(v.to_fix)}</span>}
          </span>
        ))}
      </div>
      {C && C.accounts.patterns_open > 0 && !pattern && (
        <div className="suggest" style={{ marginBottom: 12 }}>
          <Icon name="info" size={18} />
          <div style={{ flex: 1 }}><b>{n0(C.accounts.patterns_open)} flagged account{C.accounts.patterns_open === 1 ? "" : "s"} can be explained from the readings:</b>{" "}
            {Object.entries(PAT).map(([k, [l]]) => C.accounts[k.toLowerCase()] ? <a key={k} href="#" onClick={(e) => { e.preventDefault(); setPattern(k); setReview("open"); }} style={{ marginRight: 10 }}>{n0(C.accounts[k.toLowerCase()])} {l}</a> : null)}
            <span className="muted"> — reading breaks or negative volumes that are not billing errors. Check them, then reconcile.</span></div>
        </div>
      )}
      {pattern && (
        <div className="suggest" style={{ marginBottom: 12 }}>
          <Icon name="info" size={18} />
          <div style={{ flex: 1 }}>Showing accounts that look like a <b>{PAT[pattern][0]}</b>. Open one to check its readings, or reconcile all the open ones at once (wrong volumes are corrected to the consumption billed).</div>
          <button className="small" onClick={() => setBulk({ pattern: { key: pattern, label: PAT[pattern][0], reason: PAT[pattern][1], n: (C?.accounts[pattern.toLowerCase()] ?? 0) } })}>Reconcile all open</button>
          <button className="ghost small" onClick={() => setPattern("")}>Show all</button>
        </div>
      )}
      {sel.length > 0 && (
        <div className="bulk-bar">
          <b>{sel.length} selected</b>
          <button className="small" onClick={() => setBulk({ accs: sel })}>Review selected…</button>
          <button className="ghost small" onClick={async () => { if (window.confirm(`Reopen ${sel.length} account(s)?`)) { await post(`/validation/runs/${r.id}/reviews/reopen`, { accs: sel }); refresh(); } }}>Reopen</button>
          <button className="ghost small" onClick={() => setSel([])}>Clear selection</button>
        </div>
      )}
      <ErrorBox error={res.error} />
      {!res.data ? <Loading /> : (
        <>
          <div className="chips col-groups">
            <span className="muted" style={{ fontSize: 12.5 }}>Column groups:</span>
            {GROUPS.map(([k, l]) => <button key={k} className={`chip g-chip g-${k} ${hidden.includes(k) ? "" : "on"}`}
              onClick={() => setHidden(hidden.includes(k) ? hidden.filter((x) => x !== k) : [...hidden, k])}>{l}</button>)}
          </div>
          <div className="tbl-wrap val-tbl">
            <table className="grouped">
              <thead>
                <tr className="band">
                  <th colSpan={5} className="g-acct sticky-band">Account</th>
                  {show("status") && <th colSpan={3} className="g-status">Status</th>}
                  {show("read") && <th colSpan={10} className="g-read">Meter reading &amp; consumption</th>}
                  {show("vol") && <th colSpan={3} className="g-vol">Volume billed (m³)</th>}
                  {show("water") && <th colSpan={5} className="g-water">Water bill (KES)</th>}
                  {show("sewer") && <th colSpan={5} className="g-sewer">Sewer bill (KES)</th>}
                  {show("levy") && <th colSpan={3} className="g-levy">Sanitation levy (KES)</th>}
                  {show("total") && <th colSpan={3} className="g-total">Total bill (KES)</th>}
                  <th colSpan={2} className="g-note">Result</th>
                </tr>
                <tr>
                  <th className="l g-acct sticky-col"><input type="checkbox" checked={res.data.rows.length > 0 && sel.length === res.data.rows.length}
                    onChange={(e) => setSel(e.target.checked ? res.data.rows.map((x: any) => x.acc_no) : [])} title="Select all on this page" />{" "}
                    <span className="sortable" onClick={() => setSort(["acc_no", sort[0] === "acc_no" ? !sort[1] : false])}>Account{sort[0] === "acc_no" ? (sort[1] ? " ▼" : " ▲") : ""}</span></th>
                  <th className="l g-acct">Review</th><th className="l g-acct">Name</th>{th("zone", "Zone", "l g-acct")}{th("route", "Route", "l g-acct")}
                  {show("status") && <><th className="l g-status">{cur}</th><th className="l g-status">{prev}</th><th className="g-status">Same</th></>}
                  {show("read") && <><th className="g-read" title={`Current reading in the ${prev} posted listing`}>{prev} current</th><th className="g-read">Previous rdg</th>
                    <th className="g-read" title="Previous reading = last month's current reading">Same</th><th className="g-read">Current rdg</th>{th("consp", "Consumption", "g-read")}
                    <th className="g-read" title="Consumption the billing rules arrive at">Rules cons.</th><th className="g-read">Same</th>
                    <th className="l g-read">Reading {cur}</th><th className="l g-read">Reading {prev}</th><th className="l g-read">Exempt type</th></>}
                  {show("vol") && <>{th("water_billed", cur, "g-vol")}<th className="g-vol">{prev}</th>{th("water_billed_var", "Variance", "g-vol")}</>}
                  {show("water") && <>{th("water", `Billed ${cur}`, "g-water")}<th className="g-water">Per tariff</th><th className="g-water">Match</th>
                    <th className="g-water">{prev}</th>{th("water_var", "Variance", "g-water")}</>}
                  {show("sewer") && <>{th("sewer", `Billed ${cur}`, "g-sewer")}<th className="g-sewer">Per rules</th><th className="g-sewer">Match</th>
                    <th className="g-sewer">{prev}</th>{th("sewer_var", "Variance", "g-sewer")}</>}
                  {show("levy") && <><th className="g-levy">Billed</th><th className="g-levy">Per tariff</th><th className="g-levy">Match</th></>}
                  {show("total") && <>{th("total_bill", cur, "g-total")}<th className="g-total">{prev}</th>{th("total_var", "Variance", "g-total")}</>}
                  <th className="l g-note">Billing rule</th><th className="l g-note">Flags</th>
                </tr>
              </thead>
              <tbody>
                {res.data.rows.map((x: any) => (
                  <tr key={x.acc_no}>
                    <td className="l sticky-col"><input type="checkbox" checked={sel.includes(x.acc_no)}
                      onChange={(e) => setSel(e.target.checked ? [...sel, x.acc_no] : sel.filter((a) => a !== x.acc_no))} />{" "}
                      <Link to={`/account/${x.acc_no}`}>{x.acc_no}</Link></td>
                    <td className="l"><ReviewCell x={x} onClick={() => setPanel(x.acc_no)} /></td>
                    <td className="l" title={x.customer_name}>{(x.customer_name ?? "").slice(0, 24)}</td>
                    <td className="l">{x.zone}</td><td className="l">{x.route}</td>
                    {show("status") && <><td className="l t-status">{x.acc_status}</td><td className="l t-status">{x.prev_status ?? <span className="muted">new</span>}</td>
                      <Check ok={!x.prev_status || x.prev_status === x.acc_status} cls="t-status" /></>}
                    {show("read") && <><td className="t-read">{n0(x.prev_cur_rdg)}</td><td className="t-read">{n0(x.prev_rdg)}</td>
                      <Check ok={x.prev_cur_rdg === null || x.prev_rdg === null || Math.abs(x.prev_cur_rdg - x.prev_rdg) < 0.5} cls="t-read" />
                      <td className="t-read">{n0(x.cur_rdg)}</td><td className="t-read">{n2(x.consp)}</td><td className="t-read">{n2(x.computed_consumption)}</td>
                      <Check ok={x.consumption_match !== false} cls="t-read" />
                      <td className="l t-read">{x.reading ?? "–"}</td>
                      <td className={`l t-read ${(x.prev_reading ?? "") !== (x.reading ?? "") ? "diff-cell" : ""}`}>{x.prev_reading ?? "–"}</td>
                      <td className="l t-read">{x.exempt_type}</td></>}
                    {show("vol") && <><td className={`t-vol ${x.corrected_volume !== null ? "corrected" : ""}`} title={x.corrected_volume !== null ? `Corrected in review; listing had ${n0(x.original_volume)}` : ""}>
                      {n2(x.water_billed)}{x.corrected_volume !== null && <small className="was-small">was {n0(x.original_volume)}</small>}</td><td className="t-vol">{n2(x.prev_water_billed)}</td>
                      <td className="t-vol"><span className={`vchip ${vcls(x.water_billed_var, x.water_billed, x.prev_water_billed)}`}>{vtxt(x.water_billed_var, x.water_billed, x.prev_water_billed)}</span></td></>}
                    {show("water") && <><td className={`t-water ${diff(x.water, x.computed_water) ? "bad-cell" : ""}`}>{n2(x.water)}</td><td className="t-water">{n2(x.computed_water)}</td>
                      <Check ok={x.water_match} cls="t-water" /><td className="t-water">{n2(x.prev_water)}</td>
                      <td className="t-water"><span className={`vchip ${vcls(x.water_var, x.water, x.prev_water)}`}>{vtxt(x.water_var, x.water, x.prev_water)}</span></td></>}
                    {show("sewer") && <><td className={`t-sewer ${diff(x.sewer, x.computed_sewer) ? "bad-cell" : ""}`}>{n2(x.sewer)}</td><td className="t-sewer">{n2(x.computed_sewer)}</td>
                      <Check ok={x.sewer_match} cls="t-sewer" /><td className="t-sewer">{n2(x.prev_sewer)}</td>
                      <td className="t-sewer"><span className={`vchip ${vcls(x.sewer_var, x.sewer, x.prev_sewer)}`}>{vtxt(x.sewer_var, x.sewer, x.prev_sewer)}</span></td></>}
                    {show("levy") && <><td className={`t-levy ${diff(x.sanitation_levy, x.computed_levy) ? "bad-cell" : ""}`}>{n2(x.sanitation_levy)}</td>
                      <td className="t-levy">{n2(x.computed_levy)}</td><Check ok={x.levy_match} cls="t-levy" /></>}
                    {show("total") && <><td className="t-total">{n2(x.total_bill)}</td><td className="t-total">{n2(x.prev_total)}</td>
                      <td className="t-total"><span className={`vchip ${vcls(x.total_var, x.total_bill, x.prev_total)}`}>{vtxt(x.total_var, x.total_bill, x.prev_total)}</span></td></>}
                    <td className="l">{x.billing_note}</td>
                    <td className="l"><div className="flag-list">{x.flags.map((f: string) => {
                      const open = x.open_flags.includes(f);
                      return <span key={f} className={`badge ${!open ? (x.review_status === "TO_FIX" ? "fix" : "ok") : ISSUE.includes(f) ? "bad" : "warn"}`}
                        title={!open ? `${x.review_status === "TO_FIX" ? "To be corrected" : "Reconciled"}: ${x.review_reason ?? ""}${x.review_comment ? " — " + x.review_comment : ""}` : "Open"}>
                        {!open ? (x.review_status === "TO_FIX" ? "⚑ " : "✓ ") : ""}{flagName(f)}</span>;
                    })}</div></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="legend-row muted">
            <span><span className="ok-mark">✓</span> same / matches</span><span><span className="bad-mark">✗</span> differs</span>
            <span><span className="vchip v-up v-mid">+25%</span> rise of 10–50%</span><span><span className="vchip v-down v-big">−60%</span> fall of 50% or more</span>
            <span><span className="vchip v-new">new</span> nothing billed last month</span>
          </div>
          <div className="pager">
            {n0(res.data.total)} accounts · page {page} of {Math.max(1, Math.ceil(res.data.total / 50))}
            <button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev</button>
            <button className="secondary" disabled={page * 50 >= res.data.total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </>
      )}
      {panel && <ReviewPanel runId={r.id} acc={panel} onClose={() => setPanel(null)} onSaved={() => { setPanel(null); refresh(); }} />}
      {bulk && <BulkReview runId={r.id} accs={bulk.accs ?? []} pattern={bulk.pattern} reasons={C?.reasons ?? []}
        onClose={() => setBulk(null)} onSaved={() => { setBulk(null); setPattern(""); refresh(); }} />}
    </div>
  );
}

function ReviewCell({ x, onClick }: { x: any; onClick: () => void }) {
  const open = x.open_flags.length;
  if (!x.flags.length && !x.review_status) return <span className="muted">–</span>;
  const cls = open ? "rv-open" : x.review_status === "TO_FIX" ? "rv-fix" : "rv-ok";
  const txt = open ? `${open} open` : x.review_status === "TO_FIX" ? "⚑ To fix" : "✓ Reconciled";
  return <button className={`rv-btn ${cls}`} onClick={onClick}
    title={x.review_status ? `${x.review_reason ?? ""}${x.review_comment ? " — " + x.review_comment : ""}${x.reviewed_by ? " (" + x.reviewed_by + ")" : ""}` : "Review this account"}>
    {txt}{open && x.review_status ? " · new" : ""}</button>;
}
