// Service worker: makes the app installable and fast. Images/static: cache-first. Pages: show cached copy, refresh behind.
const CACHE = "fpl-v13";
self.addEventListener("install", e => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => clients.claim())));
const put = (req, r) => { if (r && r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(req, copy)); } return r; };
self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/img/")) {                     // immutable: cache first
    e.respondWith(caches.match(req).then(h => h || fetch(req).then(r => put(req, r))));
  } else if (url.pathname.startsWith("/api/")) {              // data: the page does its own stale-while-revalidate
    e.respondWith(fetch(req).then(r => put(req, r)).catch(() => caches.match(req)));
  } else {                                                    // pages + static: instant from cache, refreshed behind
    e.respondWith(caches.match(req).then(h => {
      const net = fetch(req).then(r => put(req, r)).catch(() => h);
      return h || net;
    }));
  }
});
