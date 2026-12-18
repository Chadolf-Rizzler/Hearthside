// Service worker, served at /sw.js with the web files' fingerprint below (routes/pages.py): any change to them
// installs a new worker, which waits until the person accepts the update (no skipWaiting before that).
// Pages and their files come from this version's cache, so a page never mixes two versions.
// /api/* is never cached: conversation, settings and reminders are always live.
const VERSION = "__VERSION__";
const CACHE = `hearthside-${VERSION}`;
const SHELL = ["/offline", "/static/page.js", "/static/chat.js", "/static/speech.js", "/static/listen.js",
  "/static/reminders.js", "/static/settings.js", "/static/connections.js", "/static/app.js", "/static/scene.js",
  "/static/vrm.js", "/static/style.css", "/static/mic-worklet.js", "/static/icon-192.png", "/static/icon-512.png",
  "/manifest.webmanifest"];
const PAGES = ["/", "/settings", "/errors", "/welcome"];

self.addEventListener("install", (e) => e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL))));

self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
  await self.clients.claim();
})()));

self.addEventListener("message", (e) => { if (e.data === "apply-update") self.skipWaiting(); });

async function page(request) {
  const cache = await caches.open(CACHE);
  let fresh;
  try {
    fresh = await fetch(request);
  } catch {
    return (await cache.match("/offline")) ?? Response.error(); // the computer is out of reach
  }
  if (!fresh.ok || fresh.redirected || fresh.type !== "basic") return fresh; // first launch goes to /welcome
  const kept = await cache.match(request);
  if (kept) return kept; // reachable: this version's copy, matching its cached scripts
  await cache.put(request, fresh.clone());
  return fresh;
}

async function file(request) {
  const cache = await caches.open(CACHE);
  const kept = await cache.match(request);
  if (kept) return kept;
  const fresh = await fetch(request);
  if (fresh.ok) await cache.put(request, fresh.clone()); // libraries in vendor/: kept once used
  return fresh;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (e.request.mode === "navigate" && PAGES.includes(url.pathname)) e.respondWith(page(e.request));
  else if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") e.respondWith(file(e.request));
});

// Phone notifications (push.py): the payload is {title, body, tag}; the body may be hidden by the setting.
self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data.json(); } catch { /* an empty push still shows something */ }
  e.waitUntil(self.registration.showNotification(data.title || "Hearthside",
    { body: data.body || "", tag: data.tag, icon: "/static/icon-192.png" }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window" });
    if (open.length) return open[0].focus();
    return self.clients.openWindow("/");
  })());
});
