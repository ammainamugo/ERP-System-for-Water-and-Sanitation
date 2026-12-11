import { DataCoverage, TemplateLinks } from "../cis/Ledger";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { post } from "../api";
import { JobRow, useUploadEvents, useUploads } from "../uploadQueue";
import { ErrorBox, PageHeader, useApi } from "../components/ui";
import { dateTime, month, n0 } from "../format";

const TYPES: Record<string, string> = {
  "": "–",
  listing: "Billing listing",
  sewer_method: "Sewer billing method",
  sales: "Sales / invoices",
  collections: "Collections",
  adjustments: "Adjustments",
};

export default function Uploads() {
  const list = useApi<any[]>("/uploads");
  const defaults = useApi<any>("/defaults");
  const [over, setOver] = useState(false);
  const { jobs, enqueue, cancel } = useUploads();
  const mine = jobs.filter((j) => j.url === "/uploads");
  const [stage, setStage] = useState("");
  const [period, setPeriod] = useState("");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (defaults.data && !period) setPeriod(defaults.data.pre_period.slice(0, 7));
  }, [defaults.data]);

  // poll while anything is queued/processing
  useEffect(() => {
    const pending = list.data?.some((u) => u.status === "queued" || u.status === "processing");
    if (!pending) return;
    const t = setInterval(list.reload, 2500);
    return () => clearInterval(t);
  }, [list.data]);

  useUploadEvents(() => list.reload());

  const send = (files: FileList | null) => {
    if (!files?.length) return;
    for (const f of Array.from(files)) {
      const fields: Record<string, string> = {};
      if (stage) fields.stage = stage;
      if (period && stage !== "POSTED") fields.period = period + "-01";
      enqueue({ file: f, url: "/uploads", fields,
                label: stage === "PRE" ? `Pre-billing listing · ${month(period + "-01")}` : "Type detected when loaded" });
    }
    if (input.current) input.current.value = "";
    setTimeout(list.reload, 1500);
  };

  return (
    <>
      <PageHeader title="Upload data"
        sub={<>Drop any of the billing files here: merged history files, 25.26 workbooks, sewer billing method or this month's pre-billing listing. Receipts, invoices, adjustments and past readings can also be uploaded from their own screens; everything uploaded is linked to the accounts, statements, balances and analysis. The type is detected from the headings, the data replaces the months it covers, and validation re-runs automatically. To load or correct one month of one report, use <a href="/monthly">Monthly data</a>.</>} />

      <div className="card">
        <div className="toolbar">
          <label className="f">Listing stage
            <select value={stage} onChange={(e) => setStage(e.target.value)}>
              <option value="">Auto-detect</option>
              <option value="PRE">Pre-billing (to validate)</option>
              <option value="POSTED">Posted / final</option>
            </select>
          </label>
          <label className="f">Billing month (pre-billing listing only)
            <input type="month" value={period} onChange={(e) => setPeriod(e.target.value)} />
          </label>
        </div>
        <div className={`drop ${over ? "over" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); send(e.dataTransfer.files); }}
          onClick={() => input.current?.click()}>
          <div className="big">Drop CSV / Excel files here, or click to choose</div>
          <div className="muted">billing.csv · history.csv · merged_SALES / COLLECTIONS / ADJUSTMENTS · 25.26 workbooks · sewer_billing_method.csv</div>
          <input ref={input} type="file" multiple accept=".csv,.xlsx,.xlsm,.xls" hidden onChange={(e) => send(e.target.files)} />
        </div>
        {defaults.data && defaults.data.inbox_poll_seconds > 0 && (
          <div className="muted" style={{ marginTop: 10 }}>
            Files saved into the inbox folder (<code>{defaults.data.inbox_dir}</code>) are picked up automatically
            every {defaults.data.inbox_poll_seconds}s. Monthly reports can go into its <code>listing</code>, <code>sales</code>,{" "}
            <code>collections</code> or <code>adjustments</code> subfolder, named by month (e.g. <code>October_2026.csv</code>).
          </div>
        )}
      </div>
      {mine.length > 0 && (
        <div className="card">
          <h2>This session's uploads</h2>
          <div className="jobs-grid">{[...mine].reverse().map((j) => <JobRow key={j.key} j={j} onCancel={() => cancel(j.key)} />)}</div>
          <div className="muted" style={{ marginTop: 8 }}>Files keep loading if you open another page; an alert appears when each one finishes.</div>
        </div>
      )}
      <ErrorBox error={list.error} />

      <div className="card">
        <h2>Processing history</h2>
        <div className="tbl-wrap">
          <table>
            <thead><tr>
              <th className="l">File</th><th className="l">Type</th><th className="l">Status</th>
              <th>Rows</th><th className="l">Months</th><th className="l">Result</th><th className="l">Received</th>
            </tr></thead>
            <tbody>
              {(list.data ?? []).map((u) => (
                <tr key={u.id}>
                  <td className="l" title={u.filename}>{u.filename.length > 42 ? u.filename.slice(0, 40) + "…" : u.filename}
                    {u.source === "inbox" && <span className="badge info" style={{ marginLeft: 6 }}>inbox</span>}</td>
                  <td className="l">{TYPES[u.file_type] ?? "–"}{u.stage ? ` (${u.stage === "PRE" ? "pre-billing " + month(u.period) : "posted"})` : ""}</td>
                  <td className="l"><span className={`badge ${u.status === "done" ? "ok" : u.status === "failed" ? "bad" : "warn"}`}>{u.status}</span>
                    {u.status === "processing" && u.phase && <div className="muted" style={{ fontSize: 12 }}>{u.phase}{u.progress ? ` · ${u.progress}%` : ""}</div>}</td>
                  <td>{n0(u.rows_loaded)}</td>
                  <td className="l">{u.periods ?? "–"}</td>
                  <td className="l" style={{ whiteSpace: "normal", maxWidth: 420 }}>
                    {u.message}
                    {u.status === "failed" && <button className="ghost" onClick={() => post(`/uploads/${u.id}/retry`).then(list.reload)}>Retry</button>}
                    {u.message?.includes("validation run") && <> · <Link to="/validation">view</Link></>}
                  </td>
                  <td className="l">{dateTime(u.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <TemplateLinks />
      <DataCoverage />
    </>
  );
}