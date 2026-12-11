import { useEffect, useState } from "react";
import { get } from "./api";

/** Reference data from Settings (schemes, zones, routes, statuses, service types), fetched once per page load. */
let cache: Promise<any> | null = null;
const listeners = new Set<(d: any) => void>();

export function refreshRefData() {
  cache = null;
  load().then((d) => listeners.forEach((l) => l(d))).catch(() => undefined);
}
function load() {
  if (!cache) cache = get("/settings/reference").catch((e) => { cache = null; throw e; });
  return cache;
}

export function useRefData() {
  const [d, setD] = useState<any>(null);
  useEffect(() => {
    let live = true;
    load().then((x) => live && setD(x)).catch(() => undefined);
    const l = (x: any) => live && setD(x);
    listeners.add(l);
    return () => { live = false; listeners.delete(l); };
  }, []);
  return d;
}

const codes = (rows: any[]) => rows.flatMap((s) => [s.code, ...(s.aliases ?? [])]);
/** Statuses counted as active connections (Settings → Account statuses). */
export const activeStatuses = (r: any): string[] => (r ? codes(r.statuses.filter((s: any) => s.active_connection)) : ["ON", "CONP", "CHECK METER", "CORT"]);
/** Service types a new connection can ask for (water and / or sewer). */
export const connectionServices = (r: any): { code: string; label: string }[] =>
  r ? r.services.filter((s: any) => s.water || s.sewer) : [{ code: "WATER_ONLY", label: "Water only" }, { code: "WATER_AND_SEWER", label: "Water and sewer" }, { code: "SEWER_ONLY", label: "Sewer only" }];
/** Pick the service type with exactly these water / sewer flags. */
export const serviceWith = (r: any, water: boolean, sewer: boolean, fallback: string) =>
  (r?.services ?? []).find((s: any) => !!s.water === water && !!s.sewer === sewer)?.code ?? fallback;
/** Status group (ACTIVE, PENDING, CHECK, DISCONNECTED, DORMANT, CLOSED, OTHER) of a status code. */
export const statusGroup = (r: any, code: string | null | undefined): string => {
  const c = (code ?? "").toUpperCase();
  const s = (r?.statuses ?? []).find((x: any) => x.code === c || (x.aliases ?? []).includes(c));
  return s?.grp ?? "OTHER";
};
export const statusLabel = (r: any, code: string | null | undefined) => {
  const c = (code ?? "").toUpperCase();
  return (r?.statuses ?? []).find((x: any) => x.code === c || (x.aliases ?? []).includes(c))?.label ?? code ?? "";
};
