/* AI-RJ service worker (ENG-094 PWA part): caches the player shell only. The live stream, HLS
   segments and every API call always go to the network and are never cached.
   The React build emits content-hashed bundles under /assets/; they are cached as they load
   (runtime caching), so no build-time precache list is needed. Admin pages/bundles are never cached. */
const CACHE = "airj-shell-v2";
const SHELL = ["/", "/index.html", "/manifest.webmanifest", "/icon.svg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

function isShell(url) {
  if (url.origin !== self.location.origin) return false;
  const p = url.pathname;
  if (/^\/(api|ws|internal|hls)\//.test(p) || /\.(mp3|aac|m3u8|ts|m4s|ogg|opus)$/.test(p)) return false;
  if (p.endsWith("admin.html") || /^\/assets\/admin[-.]/.test(p)) return false;
  return SHELL.includes(p) || p.startsWith("/assets/");
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET" || req.headers.has("range")) return;     // audio range requests: network only
  const url = new URL(req.url);
  if (!isShell(url)) return;
  // network first (fresh deploys show up at once), cached shell when offline
  e.respondWith(fetch(req).then((res) => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
    return res;
  }).catch(() => caches.match(req).then((r) => r || caches.match("/index.html"))));
});
