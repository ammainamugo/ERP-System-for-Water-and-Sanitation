// Customer app: the site shell works offline (account data always comes live from the server).
const CACHE = "customer-v1";
self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then((c) => c.addAll(["/"]))); });
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.startsWith("/api/")) return;
  if (u.pathname.startsWith("/assets/")) {
    e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((r) => { const c2 = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, c2)); return r; })));
  } else if (e.request.mode === "navigate") {
    e.respondWith(fetch(e.request).then((r) => { const c2 = r.clone(); caches.open(CACHE).then((c) => c.put("/", c2)); return r; }).catch(() => caches.match("/")));
  }
});
