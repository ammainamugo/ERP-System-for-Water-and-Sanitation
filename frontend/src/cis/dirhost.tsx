import { lazy, Suspense, useEffect, useState } from "react";

const RoutePanel = lazy(() => import("./geo").then((m) => ({ default: m.RoutePanel })));
const pref = () => { try { return localStorage.getItem("dirPref") ?? "app"; } catch { return "app"; } };

/** Mounted once per app (back office, staff app, portal, customer app): every "Directions" link — Google-style links and
 *  data-dir links, including those inside map pop-ups — opens the in-app route (geo.tsx), unless the user chose Google Maps.
 *  The map code loads only when a route is opened. */
export default function DirectionsHost() {
  const [to, setTo] = useState<{ p: [number, number]; label?: string } | null>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
      const a = (e.target as HTMLElement)?.closest?.("a") as HTMLAnchorElement | null;
      if (!a || a.dataset.native) return;
      let p: [number, number] | null = null;
      if (a.dataset.dir) { const [y, x] = a.dataset.dir.split(",").map(Number); if (isFinite(y) && isFinite(x)) p = [y, x]; }
      else if (a.href.startsWith("https://www.google.com/maps/dir/")) {
        const d = new URL(a.href).searchParams.get("destination")?.split(",").map(Number);
        if (d && d.length === 2 && d.every(isFinite)) p = [d[0], d[1]];
      }
      if (!p || pref() === "google") return;
      e.preventDefault();
      setTo({ p, label: a.dataset.label || undefined });
    };
    document.addEventListener("click", h, true);
    return () => document.removeEventListener("click", h, true);
  }, []);
  return to ? <Suspense fallback={null}><RoutePanel to={to.p} label={to.label} onClose={() => setTo(null)} /></Suspense> : null;
}
