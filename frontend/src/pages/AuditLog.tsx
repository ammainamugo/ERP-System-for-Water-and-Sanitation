import { useState } from "react";
import { qs } from "../api";
import { ErrorBox, Loading, PageHeader, useApi } from "../components/ui";
import { dateTime, month } from "../format";

const LABELS: Record<string, string> = { listing: "Billing listing", sales: "Sales", collections: "Collections", adjustments: "Adjustments" };

function diff(before: any, after: any) {
  if (!before || !after) return null;
  return Object.keys(after).filter((k) => k !== "period" && k !== "id" && String(before[k] ?? "") !== String(after[k] ?? ""))
    .map((k) => `${k}: ${before[k] ?? "–"} → ${after[k] ?? "–"}`).join("; ");
}

export default function AuditLog() {
  const [ds, setDs] = useState("");
  const log = useApi<any[]>(`/audit?${qs({ dataset: ds, limit: 500 })}`, [ds]);
  return (
    <>
      <PageHeader title="Change log" sub="Every month loaded, and every record added, edited or deleted in Monthly data." />
      <div className="toolbar">
        <label className="f">Report type
          <select value={ds} onChange={(e) => setDs(e.target.value)}>
            <option value="">All</option>{Object.entries(LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <ErrorBox error={log.error} />
      {!log.data ? <Loading /> : (
        <div className="card">
          <div className="tbl-wrap">
            <table>
              <thead><tr><th className="l">When</th><th className="l">Action</th><th className="l">Report</th><th className="l">Month</th>
                <th className="l">Record</th><th className="l">Details</th></tr></thead>
              <tbody>
                {log.data.map((r) => (
                  <tr key={r.id}>
                    <td className="l">{dateTime(r.at)}</td>
                    <td className="l"><span className={`badge ${r.action.startsWith("delete") ? "bad" : r.action === "update" ? "warn" : "info"}`}>{r.action.replace("_", " ")}</span></td>
                    <td className="l">{LABELS[r.dataset] ?? r.dataset}</td>
                    <td className="l">{month(r.period)}</td>
                    <td className="l">{r.record_id ?? "–"}{(r.after ?? r.before)?.acc_no ? ` · acc ${(r.after ?? r.before).acc_no}` : ""}</td>
                    <td className="l" style={{ whiteSpace: "normal", maxWidth: 520 }}>
                      {r.action === "update" ? diff(r.before, r.after)
                        : r.action === "load_month" ? `${r.after?.rows ?? ""} rows loaded (upload #${r.after?.upload_id ?? ""})`
                        : r.action === "delete_month" ? `${r.after?.rows_deleted ?? ""} rows deleted`
                        : r.action === "create" ? Object.entries(r.after ?? {}).filter(([k, v]) => v !== null && k !== "period" && k !== "stage").slice(0, 6).map(([k, v]) => `${k}: ${v}`).join("; ")
                        : Object.entries(r.before ?? {}).filter(([k, v]) => v !== null && k !== "period" && k !== "id").slice(0, 6).map(([k, v]) => `${k}: ${v}`).join("; ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </>
  );
}
