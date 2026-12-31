// Service worker: makes the app installable and fast. Images/static: cache-first. Pages: network first (always the latest UI), cache only when offline.
const CACHE = "fpl-v98";
self.addEventListener("install", e => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => clients.claim())));
const put = (req, r) => { if (r && r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(req, copy)); } return r; };
// a saved answer carries the time it was saved, so the page can say that it is not current
const saved = req => caches.match(req).then(h => {
  if (!h) return h;
  const headers = new Headers(h.headers);
  headers.set("x-saved", h.headers.get("date") || "unknown");
  return new Response(h.body, { status: h.status, headers });
});
self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname === "/api/state") return;                  // your saved plan: an old copy would overwrite newer changes when offline
  if (url.pathname.startsWith("/img/")) {                     // immutable: cache first
    e.respondWith(caches.match(req).then(h => h || fetch(req).then(r => put(req, r))));
  } else if (url.pathname.startsWith("/api/")) {              // data: the page does its own stale-while-revalidate
    e.respondWith(fetch(req).then(r => put(req, r)).catch(() => saved(req)));
  } else if (req.mode === "navigate") {                      // pages: latest version, cached copy only if offline
    e.respondWith(fetch(req).then(r => put(req, r)).catch(() => caches.match(req)));
  } else {                                                    // static (versioned by ?v=): instant from cache, refreshed behind
    e.respondWith(caches.match(req).then(h => {
      const net = fetch(req).then(r => put(req, r)).catch(() => h);
      return h || net;
    }));
  }
});
