// Service worker, served at /sw.js with the web files' fingerprint below (routes/pages.py): any change to them
// installs a new worker, which takes over at once. Pages always come from the network (out of reach: the offline
// page), and so do the app's own files, with the cache as their fallback: a cache-first worker kept showing an old
// version after every update. /static/vendor/ is cache-first: its file names carry their version. /api/* is never cached.
const VERSION = "__VERSION__";
const CACHE = `hearthside-${VERSION}`;
const SHELL = ["/offline", "/static/js/page.js", "/static/js/ui.js", "/static/js/theme.js", "/static/js/template.js",
  "/static/js/chat.js", "/static/js/speech.js", "/static/js/listen.js", "/static/js/camera.js", "/static/js/voice-maker.js", "/static/js/reminders.js", "/static/js/settings.js",
  "/static/js/connections.js", "/static/js/memory.js", "/static/js/app.js", "/static/js/unlock.js", "/static/js/scene.js", "/static/js/vrm.js", "/static/js/vrm-motion.js", "/static/js/mic-worklet.js",
  "/static/css/app.css", "/static/css/offline.css",
  "/static/css/templates/console.css", "/static/vendor/fonts/fonts.css",
  "/static/icons/logo.svg", "/static/icons/icon-192.png", "/static/icons/icon-512.png", "/manifest.webmanifest"];
const PAGES = ["/", "/settings", "/errors", "/memory", "/welcome"];

self.addEventListener("install", (e) => e.waitUntil((async () => {
  self.skipWaiting();
  await (await caches.open(CACHE)).addAll(SHELL); // what the offline page and a page open out of reach need
})()));

self.addEventListener("activate", (e) => e.waitUntil((async () => {
  for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
  await self.clients.claim();
})()));

async function page(request) {
  try {
    // revalidated: the HTTP cache may hold the old version; "manual" passes the first-launch redirect to /welcome on
    return await fetch(request.url, { cache: "no-cache", redirect: "manual" });
  } catch {
    return (await (await caches.open(CACHE)).match("/offline")) ?? Response.error(); // the computer is out of reach
  }
}

async function file(request, vendor) {
  const cache = await caches.open(CACHE);
  if (vendor) {
    const kept = await cache.match(request);
    if (kept) return kept;
  }
  let fresh;
  try {
    fresh = await fetch(request, { cache: "no-cache" });
  } catch {
    return (await cache.match(request)) ?? Response.error();
  }
  if (fresh.ok) await cache.put(request, fresh.clone());
  return fresh;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  if (e.request.mode === "navigate" && PAGES.includes(url.pathname)) e.respondWith(page(e.request));
  else if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest")
    e.respondWith(file(e.request, url.pathname.startsWith("/static/vendor/")));
});

// Phone notifications (push.py): the payload is {title, body, tag}; the body may be hidden by the setting.
self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data.json(); } catch { /* an empty push still shows something */ }
  e.waitUntil(self.registration.showNotification(data.title || "Hearthside",
    { body: data.body || "", tag: data.tag, icon: "/static/icons/icon-192.png" }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window" });
    if (open.length) return open[0].focus();
    return self.clients.openWindow("/");
  })());
});
