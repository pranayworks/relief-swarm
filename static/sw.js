// Keeps the citizen help page usable with no network: the page and its assets
// are cached, so a stranded person can still open it, fill in an SOS, and
// send it by text message or let it retry when any signal comes back.
const CACHE = "reliefswarm-help-v2";
const ASSETS = ["/help", "/static/styles.css", "/static/i18n.js", "/static/help.js", "/static/icons.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  if (!ASSETS.includes(url.pathname) && url.pathname !== "/alerts") return;
  // Network first (fresh when online), cache when the network is down.
  event.respondWith(fetch(event.request).then((response) => {
    const copy = response.clone();
    caches.open(CACHE).then((cache) => cache.put(event.request, copy));
    return response;
  }).catch(() => caches.match(event.request).then((hit) => hit || caches.match("/help"))));
});
