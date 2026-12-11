/** v4.19: when an approval needs the password confirmed (428 STEP_UP) or a segregation-of-duties justification (409 SOD_JUSTIFY),
 * the AskHost shows a dialog and the request is sent again. Without a host the error is shown as before. */
export type Asker = (kind: "step_up" | "sod", detail: any) => Promise<string | null>;
let asker: Asker | null = null;
export const setAsker = (a: Asker | null) => { asker = a; };

async function request<T>(method: string, path: string, body?: FormData | object, retried = false): Promise<T> {
  try {
    return await send<T>(method, path, body);
  } catch (e: any) {
    const code = e?.detail?.code;
    if (!retried && asker && e?.status === 428 && code === "STEP_UP") {
      if (await asker("step_up", e.detail)) return request<T>(method, path, body, true);
    }
    if (!retried && asker && e?.status === 409 && code === "SOD_JUSTIFY" && !(body instanceof FormData)) {
      const why = await asker("sod", e.detail);
      if (why) return request<T>(method, path, { ...(body ?? {}), sod_override: why, justification: why }, true);
    }
    throw e;
  }
}

async function send<T>(method: string, path: string, body?: FormData | object): Promise<T> {
  const headers: Record<string, string> = {};
  try { const d = localStorage.getItem("device_id"); if (d) headers["X-Device-Id"] = d; } catch { /* no storage */ }
  const init: RequestInit = { method, headers, credentials: "same-origin" };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) { init.body = JSON.stringify(body); headers["Content-Type"] = "application/json"; }
  const r = await fetch(`/api${path}`, init);
  if (r.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("auth:expired"));
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    let detail: any = null;
    try {
      const j = await r.json();
      detail = j.detail;
      msg = typeof j.detail === "string" ? j.detail : j.detail?.message ?? JSON.stringify(j.detail ?? j);
    } catch { /* ignore */ }
    throw Object.assign(new Error(msg), { status: r.status, detail });
  }
  const j = await r.json();
  // an approval that needs more levels (Settings → approval levels): say so wherever it was given
  if (j && typeof j === "object" && j.status === "AWAITING_APPROVAL" && j.message) window.dispatchEvent(new CustomEvent("approval:pending", { detail: j.message }));
  return j;
}

export const get = <T = any>(path: string) => request<T>("GET", path);
export const post = <T = any>(path: string, body?: FormData | object) => request<T>("POST", path, body);
export const put = <T = any>(path: string, body: object) => request<T>("PUT", path, body);
export const del = <T = any>(path: string) => request<T>("DELETE", path);
export const patch = <T = any>(path: string, body: object) => request<T>("PATCH", path, body);

export const download = (path: string) => { window.location.href = `/api${path}`; };
export const openTab = (path: string) => { window.open(`/api${path}`, "_blank"); };

export const qs = (o: Record<string, any>) =>
  Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== false)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`).join("&");
