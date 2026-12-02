/* Service worker: lets the installed app open and play without a network, for everything already opened once.
 * Pages: network first, so an update shows up at once; the cached copy is the fallback.
 * Scripts and styles with ?v=<hash>: cache first (a new build changes the hash, so the URL changes).
 * Audio: cached the first time it is played; a few MB per language at most.
 * Only works over HTTPS or on localhost (browsers do not run service workers on plain http LAN addresses). */
const PAGES = "pages-v1";
const ASSETS = "assets-v1";
const AUDIO = "audio-v1";
const KEEP = [PAGES, ASSETS, AUDIO];

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => !KEEP.includes(k)).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function networkFirst(req) {
  const cache = await caches.open(PAGES);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch (e) {
    return (await cache.match(req, { ignoreSearch: true })) || Response.error();
  }
}
async function cacheFirst(req, name) {
  const cache = await caches.open(name);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) cache.put(req, res.clone());
  return res;
}
async function staleWhileRevalidate(req) {
  const cache = await caches.open(ASSETS);
  const hit = await cache.match(req);
  const fresh = fetch(req).then((res) => { if (res.ok) cache.put(req, res.clone()); return res; }).catch(() => hit);
  return hit || fresh;
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.mode === "navigate") e.respondWith(networkFirst(req));
  else if (url.pathname.endsWith(".mp3")) e.respondWith(cacheFirst(req, AUDIO));
  else if (url.searchParams.has("v")) e.respondWith(cacheFirst(req, ASSETS));
  else e.respondWith(staleWhileRevalidate(req));
});
