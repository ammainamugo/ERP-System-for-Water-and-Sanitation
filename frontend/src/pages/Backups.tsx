/** v4.32: Admin → Backups. The daily backup at the set time and "Back up now"; each backup checked (every table in the dump, a
 * SHA-256 of every file), encrypted with the passphrase in .env, copied to a second place, kept by the retention rules; test
 * restores into a scratch database; downloads only with their own right, and logged. */
import { useState } from "react";
import { download, post, put } from "../api";
import { useAuth } from "../auth";
import { ErrorBox, Loading, PageHeader, Stat, useApi } from "../components/ui";
import { dateTime, n0 } from "../format";
import { useNotify } from "../notify";

const size = (b: number) => b == null ? "" : b > 1e9 ? `${(b / 1e9).toFixed(2)} GB` : b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${n0(b / 1e3)} kB`;
const DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"];

export default function Backups() {
  const { can } = useAuth();
  const o = useApi<any>("/admin/backups");
  const l = useApi<any[]>("/admin/backups/list");
  const ev = useApi<any[]>("/admin/backups/events");
  const notify = useNotify();
  const [f, setF] = useState<any>(null);
  const act = async (fn: () => Promise<any>, ok: (r: any) => string) => { try { const r = await fn(); notify({ tone: "success", title: "Done", text: ok(r) }); o.reload(); l.reload(); ev.reload(); }
    catch (e: any) { notify({ tone: "error", title: "Not done", text: e.message }); } };
  if (!o.data) return <><ErrorBox error={o.error} /><Loading /></>;
  const x = o.data, s = f ?? x.settings;
  const age = x.last_good ? (Date.now() - new Date(x.last_good.finished_at).getTime()) / 3600e3 : null;
  return <>
    <PageHeader title="Backups" sub="The database and the stored files, every day at the set time and whenever you ask; checked, encrypted, copied to a second place and kept by the rules below." />
    <div className="grid g4" style={{ marginBottom: 12 }}>
      <Stat label="Last good backup" value={x.last_good ? dateTime(x.last_good.finished_at) : "none yet"} hint={x.last_good ? `${size(x.last_good.size_bytes)} · ${x.last_good.kind.toLowerCase()}${x.last_good.encrypted ? " · encrypted" : ""}${x.last_good.copied_to ? " · copied" : ""}` : ""}
        tone={age == null || age > Number(x.settings.max_age_hours) ? "bad" : "ok"} />
      <Stat label="Next scheduled" value={x.next ? dateTime(x.next) : "switched off"} hint={`${x.settings.days.length === 7 ? "every day" : x.settings.days.join(", ").toLowerCase()} at ${x.settings.time}`} />
      <Stat label="Kept" value={`${x.kept.n} backup(s)`} hint={`${size(x.kept.bytes)} · ${size(x.disk.free)} free of ${size(x.disk.total)}`} tone={x.disk.free < x.kept.bytes / Math.max(1, x.kept.n) * 3 ? "warn" : undefined} />
      <Stat label="Failed (7 days)" value={x.failed_7d} tone={x.failed_7d ? "bad" : "ok"} hint={x.running ? `backup ${x.running.id} running since ${dateTime(x.running.started_at)}` : "none running"} />
    </div>
    <div style={{ display: "flex", gap: 8, marginBottom: 10 }}>{can("backups", "add") && <button disabled={!!x.running} onClick={() => act(() => post("/admin/backups/run", {}), (r) => `Backup ${r.id} started: it takes a few minutes`)}>Back up now</button>}
      <button className="secondary" onClick={() => { o.reload(); l.reload(); }}>Refresh</button></div>
    <div className="card" style={{ padding: 0, marginBottom: 12 }}><table><thead><tr><th className="l">#</th><th className="l">Started</th><th className="l">Kind</th><th className="l">Status</th><th>Size</th><th>Tables</th><th className="l">Checks</th><th /></tr></thead><tbody>
      {l.data?.map((b) => <tr key={b.id}><td className="l">{b.id}</td><td className="l">{dateTime(b.started_at)}<div className="small-note">{b.started_by}</div></td><td className="l">{b.kind.toLowerCase()}</td>
        <td className="l"><span className={`badge ${b.status === "OK" ? "ok" : b.status === "FAILED" ? "bad" : b.status === "RUNNING" ? "info" : ""}`}>{b.status.toLowerCase()}</span>{b.error && <div className="small-note bad">{b.error}</div>}</td>
        <td>{size(b.size_bytes)}</td><td>{b.tables ?? ""}</td>
        <td className="l small-note">{b.encrypted ? "encrypted · " : ""}{b.copied_to ? "copied · " : ""}{b.verified_at ? (b.verified_ok ? "files check out" : "FILES DO NOT MATCH") : ""}{b.restore_tested_at ? (b.restore_ok ? " · test restore passed" : " · TEST RESTORE FAILED") : ""}</td>
        <td style={{ whiteSpace: "normal", minWidth: 200 }}>{b.status === "OK" && <>{can("backups", "add") && <><button className="ghost small" onClick={() => act(() => post(`/admin/backups/${b.id}/check`, {}), (r) => r.ok ? "Every file is there and matches" : "A file is missing or damaged")}>Check</button>
          <button className="ghost small" onClick={() => act(() => post(`/admin/backups/${b.id}/test-restore`, {}), (r) => r.ok ? `Restored ${r.tables} tables into a scratch database: all present` : `Test restore failed: ${[...r.differences, ...r.errors].slice(0, 3).join("; ")}`)}>Test restore</button></>}
          {can("backup_download") && <><button className="ghost small" onClick={() => download(`/admin/backups/${b.id}/download/db`)}>Database</button>{b.files_file && <button className="ghost small" onClick={() => download(`/admin/backups/${b.id}/download/files`)}>Files</button>}</>}</>}</td></tr>)}
    </tbody></table></div>
    <div className="grid g2" style={{ alignItems: "start" }}>
      <div className="card"><h3 style={{ marginTop: 0 }}>Settings</h3><div className="grid g2" style={{ gap: 10 }}>
        <label className="check"><input type="checkbox" checked={!!s.enabled} onChange={(e) => setF({ ...s, enabled: e.target.checked })} /> Daily backup on</label>
        <label>Time (Nairobi)<input type="time" value={s.time} onChange={(e) => setF({ ...s, time: e.target.value })} /></label>
        <div style={{ gridColumn: "span 2", display: "flex", gap: 8, flexWrap: "wrap" }}>{DAYS.map((d) => <label key={d} className="check"><input type="checkbox" checked={s.days.includes(d)} onChange={(e) => setF({ ...s, days: e.target.checked ? [...s.days, d] : s.days.filter((x: string) => x !== d) })} />{d.toLowerCase()}</label>)}</div>
        <label className="check"><input type="checkbox" checked={!!s.include_files} onChange={(e) => setF({ ...s, include_files: e.target.checked })} /> Include uploaded files and documents</label>
        <label className="check"><input type="checkbox" checked={!!s.encrypt} onChange={(e) => setF({ ...s, encrypt: e.target.checked })} /> Encrypt (needs BACKUP_PASSPHRASE)</label>
        <label className="check"><input type="checkbox" checked={!!s.copy} onChange={(e) => setF({ ...s, copy: e.target.checked })} /> Copy to the second place (BACKUP_COPY_DIR)</label>
        <label>Alert when the last good one is older than (hours)<input type="number" value={s.max_age_hours} onChange={(e) => setF({ ...s, max_age_hours: e.target.value })} /></label>
        {["keep_daily", "keep_weekly", "keep_monthly", "keep_manual"].map((k) => <label key={k}>{{ keep_daily: "Keep daily (days)", keep_weekly: "Keep weekly (weeks)", keep_monthly: "Keep monthly (months)", keep_manual: "Keep manual backups" }[k]}<input type="number" value={s[k]} onChange={(e) => setF({ ...s, [k]: e.target.value })} /></label>)}
        <label style={{ gridColumn: "span 2" }}>Email when a backup fails (user names, commas)<input value={(s.notify ?? []).join(", ")} onChange={(e) => setF({ ...s, notify: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></label></div>
        {can("backups", "edit") && <button style={{ marginTop: 10 }} disabled={!f} onClick={() => act(() => put("/admin/backups/settings", f), () => "Saved").then(() => setF(null))}>Save</button>}
        <div className="small-note" style={{ marginTop: 8 }}>On the server: BACKUP_DIR {x.settings.env.BACKUP_DIR} · BACKUP_COPY_DIR {x.settings.env.BACKUP_COPY_DIR ?? "not set"} · BACKUP_PASSPHRASE {x.settings.env.BACKUP_PASSPHRASE}. These are set in .env, never here.</div></div>
      <div className="card" style={{ padding: 0 }}><h3 style={{ margin: 12 }}>Downloads and test restores</h3><table><tbody>
        {ev.data?.map((e) => <tr key={e.id}><td className="l small-note">{dateTime(e.at)}</td><td className="l">{e.kind.toLowerCase().replace("_", " ")} of #{e.backup_id}</td><td className="l">{e.by_user}</td><td className="l small-note">{e.note}</td></tr>)}
        {!ev.data?.length && <tr><td className="l small-note">None yet.</td></tr>}</tbody></table>
        <p className="small-note" style={{ margin: 12 }}>A real restore replaces the live database and is done on the server by the system administrator (user manual, chapter "Backup and restore"), never from the browser.</p></div>
    </div>
  </>;
}
