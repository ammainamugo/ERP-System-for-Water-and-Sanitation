import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { makeMap } from "./geo";

export type Pt = { a: string; n: string; m?: string; s?: string; r?: string; z?: string; rt?: string; y: number; x: number; v?: any };

/** Canvas map of meters (fast with 10,000+ points). Basemaps: streets / light / satellite (see geo.tsx). */
export default function MapView({ points, color, popup, focus, height = 560, onMe }: {
  points: Pt[]; color: (p: Pt) => string; popup: (p: Pt) => string; focus?: { y: number; x: number; zoom?: number } | null;
  height?: number | string; onMe?: (lat: number, lon: number) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  useEffect(() => {
    if (!el.current || map.current) return;
    const m = makeMap(el.current, { canvas: true, onFix: (f) => { if (f.final) onMe?.(f.lat, f.lon); } });
    layer.current = L.layerGroup().addTo(m);
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, []);
  useEffect(() => {
    const m = map.current, lg = layer.current;
    if (!m || !lg) return;
    lg.clearLayers();
    const rend = L.canvas({ padding: 0.3 });
    points.forEach((p) => {
      L.circleMarker([p.y, p.x], { renderer: rend, radius: 5, weight: 1, color: "#ffffff", fillColor: color(p), fillOpacity: 0.9 })
        .bindPopup(() => popup(p)).addTo(lg);
    });
    if (points.length && !focus) {
      const b = L.latLngBounds(points.map((p) => [p.y, p.x] as [number, number]));
      if (b.isValid()) m.fitBounds(b.pad(0.05), { maxZoom: 17 });
    }
  }, [points, color]);
  useEffect(() => { if (focus && map.current) map.current.setView([focus.y, focus.x], focus.zoom ?? 18); }, [focus]);
  return <div ref={el} style={{ height, width: "100%", borderRadius: 10, border: "1px solid var(--line)", zIndex: 0 }} />;
}
