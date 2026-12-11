import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

/* v4.10 maps: free basemaps with no keys, a better GPS fix and directions drawn inside the app.

   Basemaps (all free, no key; attribution shown on the map):
     streets    OpenStreetMap standard tiles, canonical host, sent with a Referer (their tile usage policy requires it:
                the "403 Access blocked" came from our same-origin Referrer-Policy, which sent none cross-origin)
     light      CARTO Voyager (OpenStreetMap data), the fallback if streets tiles are refused
     satellite  Esri World Imagery with Esri place / road labels on top: best for finding a premises on the ground
     vector     OpenFreeMap (v4.10.1): vector tiles, no keys and no view limits, sharp at every zoom; needs WebGL, so it is
                offered only where the device supports it and MapLibre GL loads only when someone picks it
   Which basemaps are offered and the default per app (office / field / customer) come from Admin → Settings → Maps
   (/api/public/maps/config); a user's own choice is remembered on the device.
   Routing (v4.10.1): the apps ask our server (/api/public/maps/route), which uses our own OSRM servers (routing/build.sh)
   and, if allowed, the public FOSSGIS servers as a fallback. Google Maps stays available as a choice. */

/** v4.12: every map zooms to street level (21). Esri imagery around Naivasha is real only to zoom 18; deeper requests
 *  return a grey "Map data not yet available" picture, so zoom 18 imagery is enlarged instead. For true house-level
 *  detail every map also has Google Maps (satellite) and Street View buttons. */
export const MAX_ZOOM = 21;
const SAT_NATIVE = 18;
export const googleSatellite = (lat: number, lon: number, zoom = 19) =>
  `https://www.google.com/maps/@?api=1&map_action=map&center=${lat.toFixed(6)},${lon.toFixed(6)}&zoom=${Math.min(21, Math.max(17, Math.round(zoom)))}&basemap=satellite`;
export const googleStreetView = (lat: number, lon: number) => `https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=${lat.toFixed(6)},${lon.toFixed(6)}`;

export const BASEMAPS: Record<string, { label: string; url: string; opts: L.TileLayerOptions; labels?: string[] }> = {
  streets: { label: "Streets", url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    opts: { maxZoom: MAX_ZOOM, maxNativeZoom: 19, attribution: "© OpenStreetMap contributors", referrerPolicy: "strict-origin-when-cross-origin" } as any },
  light: { label: "Light", url: "https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png",
    opts: { maxZoom: MAX_ZOOM, maxNativeZoom: 20, subdomains: "abcd", attribution: "© OpenStreetMap contributors © CARTO" } },
  satellite: { label: "Satellite", url: "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    opts: { maxZoom: MAX_ZOOM, maxNativeZoom: SAT_NATIVE, attribution: "Imagery © Esri, Maxar, Earthstar Geographics and the GIS User Community" },
    labels: ["https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}",
      "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}"] },
};
export const VECTOR = { label: "Vector (OpenFreeMap)",
  attribution: '<a href="https://openfreemap.org" target="_blank">OpenFreeMap</a> © <a href="https://www.openmaptiles.org/" target="_blank">OpenMapTiles</a> Data from <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>' };
export const PROFILES: Record<string, { label: string }> = { car: { label: "Drive" }, foot: { label: "Walk" }, bike: { label: "Bicycle" } };

export type MapConfig = { basemaps: string[]; vector_style_url: string; defaults: Record<string, string>; routing: { mode: string; own: Record<string, boolean> } };
const FALLBACK_CFG: MapConfig = { basemaps: ["streets", "light", "satellite", "vector"], vector_style_url: "https://tiles.openfreemap.org/styles/liberty",
  defaults: { office: "streets", field: "streets", customer: "light" }, routing: { mode: "auto", own: {} } };
let CFG: MapConfig | null = null;
export const mapConfig: Promise<MapConfig> = fetch("/api/public/maps/config").then((r) => (r.ok ? r.json() : FALLBACK_CFG)).catch(() => FALLBACK_CFG)
  .then((c) => (CFG = c));
/** Which app this page is (body data-app): office, field or customer — each has its own default basemap. */
const appKind = () => (typeof document !== "undefined" && document.body?.dataset.app) || "office";
export const webgl = (() => { try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } })();

/** OpenFreeMap as a Leaflet layer: MapLibre GL (and its CSS) is downloaded only when this layer is switched on. */
const VectorLayer: any = (L.Layer as any).extend({
  options: { attribution: VECTOR.attribution },
  initialize(style: string) { this._style = style; },
  onAdd(map: L.Map) {
    this._host = map;
    Promise.all([import("@maplibre/maplibre-gl-leaflet"), import("maplibre-gl/dist/maplibre-gl.css")]).then(([mod]: any) => {
      if (this._host !== map) return;
      this._gl = mod.maplibreGL({ style: this._style, attribution: "" });
      this._gl.addTo(map);
      // only a failed style or a lost WebGL context means the map cannot show; a single missing tile does not
      this._gl.getMaplibreMap?.().on("error", (e: any) => { console.warn("vector map:", e?.error?.message ?? e); if (!this._gl?.getMaplibreMap?.().isStyleLoaded?.()) map.fire("vectorerror"); });
    }).catch((e) => { console.warn("vector map:", e); map.fire("vectorerror"); });
    return this;
  },
  onRemove(map: L.Map) { this._host = null; if (this._gl) { map.removeLayer(this._gl); this._gl = null; } return this; },
});
export const DEFAULT_CENTER: [number, number] = [-0.716, 36.43];

const store = {
  get: (k: string, d: string) => { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};
export const dirPref = () => store.get("dirPref", "app");
export const setDirPref = (v: "app" | "google") => store.set("dirPref", v);
export const googleDirections = (lat: number, lon: number) => `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}`;

/** Basemap layer (with its label overlays) by key. */
function layerFor(key: string): L.Layer {
  const b = BASEMAPS[key] ?? BASEMAPS.streets;
  const base = L.tileLayer(b.url, b.opts);
  if (!b.labels) return base;
  return L.layerGroup([base, ...b.labels.map((u) => L.tileLayer(u, { maxZoom: MAX_ZOOM, maxNativeZoom: 19, pane: "overlayPane", opacity: 0.9 }))]);
}

/** A Leaflet map with the free basemaps, a layer switch (remembered), an automatic fallback if tiles are refused,
 *  and a "where am I" button that waits for a good GPS fix and draws the accuracy circle. */
export function makeMap(el: HTMLElement, opts: { center?: [number, number]; zoom?: number; base?: string; canvas?: boolean; onFix?: (f: Fix) => void; focus?: [number, number] } = {}) {
  const m = L.map(el, { preferCanvas: !!opts.canvas, zoomControl: true, maxZoom: MAX_ZOOM }).setView(opts.center ?? DEFAULT_CENTER, opts.zoom ?? 13);
  const layers: Record<string, L.Layer> = Object.fromEntries(Object.keys(BASEMAPS).map((k) => [k, layerFor(k)]));
  const label = (k: string) => (k === "vector" ? VECTOR.label : BASEMAPS[k].label);
  const saved = (() => { try { return localStorage.getItem("basemap"); } catch { return null; } })();
  let cur = "";
  const ctl = L.control.layers({}, undefined, { position: "topright" }).addTo(m);
  let auto = false;      // switches made by the app (default, fallback) are not the user's choice and are not remembered
  const show = (k: string) => { auto = true; if (cur && layers[cur]) m.removeLayer(layers[cur]); cur = k; layers[k].addTo(m); auto = false; };
  // offered basemaps and the default come from Admin → Settings → Maps; the vector map only where WebGL works
  const setup = (c: MapConfig) => {
    const offered = c.basemaps.filter((k) => k !== "vector" || webgl);
    if (offered.includes("vector") && !layers.vector) layers.vector = new VectorLayer(c.vector_style_url);
    if (!offered.length) offered.push("streets");
    offered.forEach((k) => ctl.addBaseLayer(layers[k], label(k)));
    const want = opts.base ?? (saved && offered.includes(saved) ? saved : c.defaults[appKind()] ?? offered[0]);
    show(offered.includes(want) ? want : offered[0]);
  };
  let gone = false;
  m.on("unload", () => { gone = true; });
  if (CFG) setup(CFG);
  else { show("streets"); mapConfig.then((c) => { if (!gone) setup(c); }); }
  m.on("baselayerchange", (e: any) => { const k = Object.keys(layers).find((x) => layers[x] === e.layer); if (k) { cur = k; if (!auto) try { localStorage.setItem("basemap", k); } catch { /* */ } } });
  // fallback: a raster basemap that keeps failing (blocked, provider down) is swapped for the next one, each tried once;
  // a vector map that cannot load (no WebGL memory, blocked) goes back to Streets; with no internet one clear note says so
  const tried = new Set<string>();
  let errors = 0, loads = 0, note = "";
  const say = (t: string) => { if (note) m.attributionControl.removeAttribution(note); note = `<span class="map-note">${t}</span>`; m.attributionControl.addAttribution(note); };
  const swap = (from: string) => {
    tried.add(from);
    const next = ["streets", "light", "satellite"].find((x) => !tried.has(x));
    errors = 0; loads = 0;
    if (!next) { say("Map tiles could not be loaded: check the internet connection. Points, pins and GPS still work."); return; }
    show(next);
    say(`${label(next)} map used: the ${label(from)} map did not load`);
  };
  m.on("vectorerror", () => { if (cur === "vector") swap("vector"); });
  const watch = (k: string, l: L.Layer) => {
    const tl = (l instanceof L.TileLayer ? l : (l as L.LayerGroup).getLayers()[0]) as L.TileLayer;
    tl.on("tileload", () => { loads++; if (note && k === cur) { m.attributionControl.removeAttribution(note); note = ""; } });
    tl.on("tileerror", () => {
      if (k !== cur) return;
      errors++;
      if (errors < 6 || loads >= 2) return;
      swap(k);
    });
  };
  Object.keys(BASEMAPS).forEach((k) => watch(k, layers[k]));
  const me = L.layerGroup().addTo(m);
  const Loc = L.Control.extend({
    onAdd() {
      const b = L.DomUtil.create("button", "map-me");
      b.innerHTML = "◎"; b.title = "Where am I (waits for a good GPS fix)"; b.type = "button";
      L.DomEvent.on(b, "click", (e) => {
        L.DomEvent.stop(e);
        b.classList.add("busy");
        let first = true;
        bestFix((f) => {
          drawFix(me, f);
          if (first) { m.setView([f.lat, f.lon], Math.max(m.getZoom(), 17)); first = false; }
          opts.onFix?.(f);
        }, { done: () => b.classList.remove("busy") });
      });
      return b;
    },
  });
  new Loc({ position: "topleft" }).addTo(m);
  // open the place now in view (or the pin on a single-point map) in Google Maps: satellite to house level, or Street View
  const Google = L.Control.extend({
    onAdd() {
      const box = L.DomUtil.create("div", "map-google");
      const link = (txt: string, title: string, url: () => string) => {
        const a = L.DomUtil.create("a", "", box) as HTMLAnchorElement;
        a.textContent = txt; a.title = title; a.target = "_blank"; a.rel = "noreferrer"; a.href = "#";
        const set = () => { a.href = url(); };
        L.DomEvent.on(a, "mousedown touchstart focus", set);
        L.DomEvent.on(a, "click", (e) => { set(); L.DomEvent.stopPropagation(e); });
        return a;
      };
      const at = () => (opts.focus ?? [m.getCenter().lat, m.getCenter().lng]) as [number, number];
      link("Google", "Open this place in Google Maps (satellite): zooms to houses and gates", () => { const [la, lo] = at(); return googleSatellite(la, lo, Math.max(m.getZoom() + 1, 19)); });
      link("Street View", "Open Google Street View here (where Google has driven the road)", () => { const [la, lo] = at(); return googleStreetView(la, lo); });
      L.DomEvent.disableClickPropagation(box);
      return box;
    },
  });
  new Google({ position: "topleft" }).addTo(m);
  (m as any)._baseCtl = ctl;
  return m;
}

export type Fix = { lat: number; lon: number; acc: number; final?: boolean };

/** Your position with its accuracy circle. */
export function drawFix(group: L.LayerGroup, f: Fix) {
  group.clearLayers();
  L.circle([f.lat, f.lon], { radius: f.acc, color: "#1E73BE", weight: 1, fillColor: "#1E73BE", fillOpacity: 0.12, interactive: false }).addTo(group);
  L.circleMarker([f.lat, f.lon], { radius: 7, color: "#fff", weight: 3, fillColor: "#1E73BE", fillOpacity: 1 }).bindTooltip(`You (±${Math.round(f.acc)} m)`).addTo(group);
}

/** GPS done properly: high accuracy, no cached position, keep watching and report each better fix until the accuracy
 *  is good enough (target, default 10 m) or time runs out (default 25 s). The first fix on a phone is often a cell-tower
 *  guess hundreds of metres off; waiting a few seconds lets the GPS settle. Returns a cancel function. */
export function bestFix(onFix: (f: Fix) => void, o: { target?: number; maxMs?: number; done?: (best: Fix | null, why: string) => void } = {}) {
  const target = o.target ?? 10, maxMs = o.maxMs ?? 25000;
  let best: Fix | null = null, id: number | null = null, over = false;
  const finish = (why: string) => {
    if (over) return; over = true;
    if (id !== null) navigator.geolocation.clearWatch(id);
    clearTimeout(t);
    if (best) onFix({ ...best, final: true });
    o.done?.(best, why);
  };
  if (!navigator.geolocation) { o.done?.(null, "This device has no location service"); return () => undefined; }
  id = navigator.geolocation.watchPosition((p) => {
    const f = { lat: +p.coords.latitude.toFixed(6), lon: +p.coords.longitude.toFixed(6), acc: p.coords.accuracy };
    if (!best || f.acc < best.acc) { best = f; onFix(f); }
    if (f.acc <= target) finish("good");
  }, (e) => finish(e.code === 1 ? "Location permission was refused" : "Location is not available here"), { enableHighAccuracy: true, maximumAge: 0, timeout: maxMs });
  const t = setTimeout(() => finish(best ? "time" : "No GPS fix yet: go outside or near a window, or tap the map"), maxMs);
  return () => finish("cancel");
}

/** A small map with one point (replaces the OpenStreetMap iframe). */
export function MiniMap({ lat, lon, height = 220, label }: { lat: number; lon: number; height?: number; label?: string }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  useEffect(() => {
    if (!el.current) return;
    const m = makeMap(el.current, { center: [lat, lon], zoom: 17, focus: [lat, lon] });
    L.circleMarker([lat, lon], { radius: 9, color: "#fff", weight: 3, fillColor: "#D9480F", fillOpacity: 1 }).bindTooltip(label ?? "Meter").addTo(m);
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, [lat, lon]);
  return <div ref={el} className="mini-map" style={{ height }} />;
}

// ------------------------------------------------------------------ in-app directions
type Step = { text: string; dist: number; name: string };
type Route = { dist: number; dur: number; line: [number, number][]; steps: Step[] };

const TURN: Record<string, string> = { left: "left", right: "right", "slight left": "slightly left", "slight right": "slightly right", "sharp left": "sharp left",
  "sharp right": "sharp right", straight: "straight on", uturn: "make a U-turn" };
function stepText(s: any): string {
  const m = s.maneuver ?? {}, road = s.name ? ` onto ${s.name}` : "";
  const dir = TURN[m.modifier] ?? m.modifier ?? "";
  switch (m.type) {
    case "depart": return `Head ${["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][Math.round((m.bearing_after ?? 0) / 45) % 8]}${s.name ? ` on ${s.name}` : ""}`;
    case "arrive": return "Arrive at the destination";
    case "roundabout": case "rotary": return `At the roundabout take exit ${m.exit ?? ""}${road}`.replace("  ", " ");
    case "merge": return `Merge ${dir}${road}`;
    case "fork": return `Keep ${dir} at the fork${road}`;
    case "end of road": return `At the end of the road turn ${dir}${road}`;
    case "continue": case "new name": return `Continue ${dir === "straight on" ? "" : dir}${road}`.replace("  ", " ");
    default: return dir === "straight on" ? `Go straight on${road}` : dir ? `Turn ${dir}${road}` : `Continue${road}`;
  }
}

export async function route(from: [number, number], to: [number, number], profile = "car"): Promise<Route & { servedBy?: string }> {
  const r = await fetch(`/api/public/maps/route/${PROFILES[profile] ? profile : "car"}/${from[1].toFixed(6)},${from[0].toFixed(6)};${to[1].toFixed(6)},${to[0].toFixed(6)}`);
  let j: any = null;
  try { j = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(j?.detail ?? `Routing answered ${r.status}`);
  if (j.code !== "Ok" || !j.routes?.length) throw new Error(j.code === "NoRoute" ? "No road route found between these points" : "No route found between these points");
  const rt = j.routes[0];
  return { dist: rt.distance, dur: rt.duration, line: rt.geometry.coordinates.map(([x, y]: number[]) => [y, x]), servedBy: j.served_by,
    steps: rt.legs.flatMap((l: any) => l.steps).map((s: any) => ({ text: stepText(s), dist: s.distance, name: s.name })) };
}

export const km = (m: number) => m >= 1000 ? `${(m / 1000).toFixed(m >= 10000 ? 0 : 1)} km` : `${Math.round(m)} m`;
export const mins = (s: number) => s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min` : `${Math.max(1, Math.round(s / 60))} min`;
export const haversine = (a: [number, number], b: [number, number]) => {
  const R = 6371000, r = Math.PI / 180, dl = (b[0] - a[0]) * r, dn = (b[1] - a[1]) * r;
  const h = Math.sin(dl / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(dn / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
};

/** Directions inside the app: the route from where you are to the meter / premises on our map, distance, time and
 *  turn-by-turn steps; follows you as you move and re-routes when you leave the route. Google Maps is one tap away. */
export function RoutePanel({ to, label, onClose }: { to: [number, number]; label?: string; onClose: () => void }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const lay = useRef<{ route: L.LayerGroup; me: L.LayerGroup } | null>(null);
  const [profile, setProfile] = useState(store.get("routeProfile", "car"));
  const [from, setFrom] = useState<Fix | null>(null);
  const [r, setR] = useState<(Route & { servedBy?: string }) | null>(null);
  const [msg, setMsg] = useState("Finding where you are…");
  const [follow, setFollow] = useState(true);
  const [pref, setPref] = useState(dirPref());
  const routedFrom = useRef<[number, number] | null>(null);
  useEffect(() => {
    if (!el.current) return;
    const m = makeMap(el.current, { center: to, zoom: 16 });
    L.circleMarker(to, { radius: 10, color: "#fff", weight: 3, fillColor: "#D9480F", fillOpacity: 1 }).bindTooltip(label ?? "Destination", { permanent: false }).addTo(m);
    lay.current = { route: L.layerGroup().addTo(m), me: L.layerGroup().addTo(m) };
    map.current = m;
    return () => { m.remove(); map.current = null; };
  }, []);
  // keep following the phone; the first good fix starts the route
  useEffect(() => {
    if (!navigator.geolocation) { setMsg("This device has no location service: the destination is shown on the map."); return; }
    const id = navigator.geolocation.watchPosition((p) => {
      const f = { lat: p.coords.latitude, lon: p.coords.longitude, acc: p.coords.accuracy };
      setFrom(f);
      if (lay.current) drawFix(lay.current.me, f);
    }, (e) => setMsg(e.code === 1 ? "Location permission was refused: allow it to get a route from where you are." : "Location not available yet."),
    { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
    return () => navigator.geolocation.clearWatch(id);
  }, []);
  const offRoute = (f: Fix, line: [number, number][]) => line.length ? Math.min(...line.filter((_, i) => i % 3 === 0).map((p) => haversine([f.lat, f.lon], p))) > Math.max(60, f.acc * 1.5) : true;
  useEffect(() => {
    if (!from) return;
    const here: [number, number] = [from.lat, from.lon];
    const need = !r || !routedFrom.current || (profile !== (routedFrom.current as any).profile) || (offRoute(from, r.line) && haversine(here, routedFrom.current) > 40);
    if (follow && map.current && r) map.current.panTo(here, { animate: true });
    if (!need) return;
    routedFrom.current = Object.assign([...here], { profile }) as any;
    setMsg("Working out the route…");
    route(here, to, profile).then((x) => {
      setR(x); setMsg("");
      const g = lay.current?.route; if (!g || !map.current) return;
      g.clearLayers();
      L.polyline(x.line, { color: "#ffffff", weight: 9, opacity: 0.9 }).addTo(g);
      L.polyline(x.line, { color: "#1E73BE", weight: 5 }).addTo(g);
      if (!r) map.current.fitBounds(L.latLngBounds([...x.line, to]).pad(0.15));
    }).catch((e) => {
      const why = /fetch|network/i.test(e.message) ? "The routing service could not be reached" : e.message;
      setMsg(`${why}: the straight line is shown (${km(haversine(here, to))}). Open in Google Maps for turn-by-turn.`);
      const g = lay.current?.route; if (g) { g.clearLayers(); L.polyline([here, to], { color: "#9AA5B1", dashArray: "6 6", weight: 3 }).addTo(g); }
      map.current?.fitBounds(L.latLngBounds([here, to]).pad(0.25));
    });
  }, [from, profile]);
  const left = r && from ? haversine([from.lat, from.lon], to) : null;
  return (
    <div className="modal-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal wide route-modal">
        <div className="modal-head"><h2 style={{ margin: 0, flex: 1 }}>Directions{label ? ` · ${label}` : ""}</h2>
          <button className="ghost" onClick={onClose} aria-label="Close">✕</button></div>
        <div className="route-bar">
          <div className="seg">{Object.entries(PROFILES).map(([k, p]) => <button key={k} type="button" className={profile === k ? "on" : ""} onClick={() => { setProfile(k); store.set("routeProfile", k); }}>{p.label}</button>)}</div>
          {r && <span className="route-sum"><b>{km(r.dist)}</b> · about <b>{mins(r.dur)}</b>{left != null && left < 40 ? " · you have arrived" : ""}</span>}
          <span className="spacer" />
          <label className="check"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> follow me</label>
          <a className="btn secondary small" href={googleDirections(to[0], to[1])} target="_blank" rel="noreferrer" data-native="1">Open in Google Maps</a>
        </div>
        {msg && <div className="small-note" style={{ margin: "6px 0" }}>{msg}</div>}
        <div className="route-body">
          <div ref={el} className="route-map" />
          <ol className="route-steps">{(r?.steps ?? []).map((s, i) => <li key={i}><span>{s.text}</span>{s.dist > 0 && <small>{km(s.dist)}</small>}</li>)}
            {!r && <li className="muted">Steps appear once your position is found.</li>}</ol>
        </div>
        <div className="route-foot small-note">
          <span>Accuracy: {from ? `±${Math.round(from.acc)} m` : "–"} · Destination {to[0].toFixed(6)}, {to[1].toFixed(6)} · Route: {r?.servedBy === "own" ? "our routing server" : r?.servedBy === "public" ? "public OSRM server (FOSSGIS)" : "–"} · map data © OpenStreetMap</span>
          <span className="spacer" />
          <label className="check"><input type="checkbox" checked={pref === "google"} onChange={(e) => { const v = e.target.checked ? "google" : "app"; setDirPref(v); setPref(v); }} /> Always open directions in Google Maps instead</label>
        </div>
      </div>
    </div>
  );
}
