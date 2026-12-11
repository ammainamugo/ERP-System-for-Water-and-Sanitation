/**
 * Background upload manager.
 *
 * Files are queued here rather than in a page, so moving to another page does not
 * stop them: the queue lives at the top of the app and keeps sending files one at a
 * time, then follows each through the server's processing until it is loaded.
 * Every finished file raises a system alert and an "uploads:changed" event that
 * pages listen to so their tables refresh.
 */
import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { get } from "./api";
import { Icon } from "./icons";
import { useNotify } from "./notify";

export type JobState = "waiting" | "uploading" | "queued" | "processing" | "done" | "failed" | "cancelled";
export type Job = {
  key: string;
  file: File;
  label: string;            // e.g. "Sales summary · October 2026"
  url: string;              // API path to POST to
  fields: Record<string, string>;
  dataset?: string;
  period?: string;
  state: JobState;
  sent: number;
  total: number;
  serverId?: number;
  progress?: number;        // server processing 0-100
  phase?: string;
  message?: string;
};

type Ctx = {
  jobs: Job[];
  enqueue: (j: Pick<Job, "file" | "label" | "url" | "fields" | "dataset" | "period">) => string;
  cancel: (key: string) => void;
  clearFinished: () => void;
  active: number;
};
const UploadCtx = createContext<Ctx>(null as any);
export const useUploads = () => useContext(UploadCtx);

const TYPE_NAMES: Record<string, string> = { listing: "Billing listing", sales: "Sales summary", collections: "Collections",
  adjustments: "Adjustments", sewer_method: "Sewer billing method" };
const FINAL: JobState[] = ["done", "failed", "cancelled"];
export const mb = (b: number) => (b >= 1 << 20 ? `${(b / (1 << 20)).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`);

/** Listen for finished uploads (from this tab or the inbox). */
export function useUploadEvents(fn: (d: { dataset?: string; period?: string; status: string }) => void) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const h = (e: Event) => ref.current((e as CustomEvent).detail);
    window.addEventListener("uploads:changed", h);
    return () => window.removeEventListener("uploads:changed", h);
  }, []);
}
const emit = (detail: object) => window.dispatchEvent(new CustomEvent("uploads:changed", { detail }));

function send(job: Job, onProgress: (sent: number, total: number) => void, xhrRef: (x: XMLHttpRequest) => void) {
  return new Promise<any>((resolve, reject) => {
    const fd = new FormData();
    fd.append("file", job.file);
    Object.entries(job.fields).forEach(([k, v]) => fd.append(k, v));
    const x = new XMLHttpRequest();
    xhrRef(x);
    x.open("POST", `/api${job.url}`);
    x.upload.onprogress = (e) => onProgress(e.loaded, e.lengthComputable ? e.total : job.file.size);
    x.onload = () => {
      let body: any = null;
      try { body = JSON.parse(x.responseText); } catch { /* not JSON */ }
      if (x.status >= 200 && x.status < 300) resolve(body);
      else reject(new Error(typeof body?.detail === "string" ? body.detail : `${x.status} ${x.statusText}`));
    };
    x.onerror = () => reject(new Error("The connection to the server was lost while sending the file."));
    x.onabort = () => reject(new Error("cancelled"));
    x.send(fd);
  });
}

export function UploadProvider({ children }: { children: ReactNode }) {
  const notify = useNotify();
  const [jobs, setJobs] = useState<Job[]>([]);
  const jobsRef = useRef(jobs);
  jobsRef.current = jobs;
  const xhr = useRef<Record<string, XMLHttpRequest>>({});
  const busy = useRef(false);
  const seq = useRef(0);

  const patch = useCallback((key: string, p: Partial<Job>) =>
    setJobs((all) => all.map((j) => (j.key === key ? { ...j, ...p } : j))), []);

  const told = useRef(new Set<string>());
  const finish = useCallback((job: Job, ok: boolean, message: string) => {
    if (told.current.has(job.key)) return;
    told.current.add(job.key);
    const warn = ok && /WARNING|NOTE:/.test(message);
    notify({
      tone: !ok ? "error" : warn ? "warning" : "success",
      title: ok ? `Upload complete: ${job.label}` : `Upload failed: ${job.label}`,
      text: `${job.file.name}: ${message}`,
      link: ok && /validation run/.test(message) ? ["/validation", "Open validation"] : undefined,
    });
    emit({ dataset: job.dataset, period: job.period, status: ok ? "done" : "failed" });
  }, [notify]);

  // send waiting files one at a time
  useEffect(() => {
    if (busy.current) return;
    const next = jobs.find((j) => j.state === "waiting");
    if (!next) return;
    busy.current = true;
    patch(next.key, { state: "uploading", sent: 0, total: next.file.size });
    send(next, (sent, total) => patch(next.key, { sent, total }), (x) => (xhr.current[next.key] = x))
      .then((r) => {
        if (r?.id === undefined) throw new Error("The server did not accept the file.");
        patch(next.key, { state: r.status === "processing" ? "processing" : "queued", serverId: r.id,
                          sent: next.file.size, phase: "Waiting to be processed" });
      })
      .catch((e: Error) => {
        if (e.message === "cancelled") { patch(next.key, { state: "cancelled" }); return; }
        patch(next.key, { state: "failed", message: e.message });
        finish(next, false, e.message);
      })
      .finally(() => { delete xhr.current[next.key]; busy.current = false; setJobs((a) => [...a]); });
  }, [jobs, patch, finish]);

  // follow files through the server's processing
  const following = jobs.some((j) => (j.state === "queued" || j.state === "processing") && j.serverId);
  useEffect(() => {
    if (!following) return;
    const tick = async () => {
      for (const j of jobsRef.current.filter((x) => (x.state === "queued" || x.state === "processing") && x.serverId)) {
        try {
          const u = await get<any>(`/uploads/${j.serverId}`);
          if (u.status === "done" || u.status === "failed") {
            // name what the file turned out to be, e.g. "Collections · Dec 2020 - Oct 2026"
            const label = j.url === "/uploads" && u.file_type
              ? [TYPE_NAMES[u.file_type] ?? u.file_type, u.stage === "PRE" ? "pre-billing" : null, u.periods].filter(Boolean).join(" · ")
              : j.label;
            patch(j.key, { state: u.status, progress: 100, phase: undefined, message: u.message, label });
            finish({ ...j, label }, u.status === "done", u.message ?? "");
          } else {
            patch(j.key, { state: u.status === "processing" ? "processing" : "queued", progress: u.progress ?? undefined,
                           phase: u.status === "queued" ? "Waiting for the file ahead of it" : u.phase ?? "Processing" });
          }
        } catch { /* server busy or restarting; try again next tick */ }
      }
    };
    tick();
    const t = setInterval(tick, 1500);
    return () => clearInterval(t);
  }, [following, patch, finish]);

  // warn before closing the browser tab while a file is still being sent
  const sending = jobs.some((j) => j.state === "waiting" || j.state === "uploading");
  useEffect(() => {
    if (!sending) return;
    const h = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [sending]);

  useInboxAlerts(notify);

  const enqueue: Ctx["enqueue"] = (j) => {
    const key = `u${++seq.current}`;
    setJobs((all) => [...all, { ...j, key, state: "waiting", sent: 0, total: j.file.size }]);
    return key;
  };
  const cancel = (key: string) => {
    const j = jobsRef.current.find((x) => x.key === key);
    if (!j) return;
    if (j.state === "uploading") xhr.current[key]?.abort();
    else if (j.state === "waiting") patch(key, { state: "cancelled" });
  };
  const clearFinished = () => setJobs((all) => all.filter((j) => !FINAL.includes(j.state)));
  const active = jobs.filter((j) => !FINAL.includes(j.state)).length;

  return (
    <UploadCtx.Provider value={{ jobs, enqueue, cancel, clearFinished, active }}>
      {children}
      <UploadPanel />
    </UploadCtx.Provider>
  );
}

/** Alerts for files dropped into the inbox folder, which are loaded without anyone on the screen. */
function useInboxAlerts(notify: ReturnType<typeof useNotify>) {
  useEffect(() => {
    const opened = Date.now();
    const told = new Set<number>();
    const tick = async () => {
      try {
        const list = await get<any[]>("/uploads?limit=20");
        for (const u of list) {
          if (u.source !== "inbox" || told.has(u.id) || !["done", "failed"].includes(u.status)) continue;
          told.add(u.id);
          if (!u.finished_at || new Date(u.finished_at).getTime() < opened) continue;
          notify({ tone: u.status === "failed" ? "error" : /WARNING/.test(u.message ?? "") ? "warning" : "success",
                   title: `Inbox file ${u.status === "failed" ? "failed" : "loaded"}`,
                   text: `${u.filename}: ${u.message ?? ""}`, link: ["/uploads", "View upload history"] });
          emit({ dataset: u.file_type, status: u.status });
        }
      } catch { /* ignore */ }
    };
    tick();
    const t = setInterval(tick, 15000);
    return () => clearInterval(t);
  }, [notify]);
}

export function JobRow({ j, onCancel }: { j: Job; onCancel?: () => void }) {
  const pctSent = j.total ? Math.round((j.sent / j.total) * 100) : 0;
  let text = "", bar = 0, cls = "";
  switch (j.state) {
    case "waiting": text = "Waiting to send"; break;
    case "uploading": text = `Sending ${mb(j.sent)} of ${mb(j.total)} · ${pctSent}%`; bar = pctSent; cls = "send"; break;
    case "queued": text = j.phase ?? "Waiting to be processed"; bar = 100; cls = "proc wait"; break;
    case "processing": text = `${j.phase ?? "Processing"}…`; bar = Math.max(5, j.progress ?? 5); cls = "proc"; break;
    case "done": text = j.message ?? "Loaded"; bar = 100; cls = /WARNING/.test(j.message ?? "") ? "warn" : "ok"; break;
    case "failed": text = j.message ?? "Failed"; bar = 100; cls = "bad"; break;
    case "cancelled": text = "Cancelled"; break;
  }
  return (
    <div className="job">
      <div className="job-head">
        <Icon name="file" size={15} />
        <span className="job-name" title={j.file.name}>{j.file.name}</span>
        <span className="job-size">{mb(j.file.size)}</span>
        {onCancel && (j.state === "waiting" || j.state === "uploading") &&
          <button className="ghost small" onClick={onCancel} title="Cancel">Cancel</button>}
      </div>
      <div className="job-label">{j.label}</div>
      <div className={`bar ${cls}`}><span style={{ width: `${bar}%` }} /></div>
      <div className={`job-text ${j.state}`} title={text}>{text}</div>
    </div>
  );
}

function UploadPanel() {
  const { jobs, cancel, clearFinished, active } = useUploads();
  const [open, setOpen] = useState(true);
  useEffect(() => { if (active) setOpen(true); }, [active]);
  if (!jobs.length) return null;
  const done = jobs.length - active;
  return (
    <div className={`upload-panel ${open ? "" : "min"}`}>
      <div className="up-head" onClick={() => setOpen(!open)}>
        <Icon name="upload" size={16} />
        <b>{active ? `Uploading ${active} file${active > 1 ? "s" : ""}` : `${done} upload${done > 1 ? "s" : ""} finished`}</b>
        <span className="spacer" />
        {!active && <button className="ghost small" onClick={(e) => { e.stopPropagation(); clearFinished(); }}>Clear</button>}
        <span className={`chev ${open ? "open" : ""}`}><Icon name="chevron" size={16} /></span>
      </div>
      {open && (
        <div className="up-body">
          {[...jobs].reverse().map((j) => <JobRow key={j.key} j={j} onCancel={() => cancel(j.key)} />)}
          {active > 0 && <div className="up-note">You can keep working on other pages; files continue in the background. Keep this browser tab open until sending finishes.</div>}
        </div>
      )}
    </div>
  );
}
