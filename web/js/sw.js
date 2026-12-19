// Service worker, served at /sw.js with the web files' fingerprint below (routes/pages.py): any change to them
// installs a new worker, which waits until the person accepts the update (no skipWaiting before that).
// Pages and their files come from this version's cache, so a page never mixes two versions.
// /api/* is never cached: conversation, settings and reminders are always live.
const VERSION = "__VERSION__";
const CACHE = `hearthside-${VERSION}`;
const SHELL = ["/offline", "/static/js/page.js", "/static/js/ui.js", "/static/js/theme.js", "/static/js/template.js",
  "/static/js/chat.js", "/static/js/speech.js", "/static/js/listen.js", "/static/js/reminders.js", "/static/js/settings.js",
  "/static/js/connections.js", "/static/js/app.js", "/static/js/scene.js", "/static/js/vrm.js", "/static/js/mic-worklet.js",
  "/static/css/hearthside.css", "/static/css/use.css", "/static/css/app.css", "/static/css/offline.css",
  "/static/css/templates/console.css", "/static/vendor/fonts/fonts.css",
  "/static/icons/icon-192.png", "/static/icons/icon-512.png", "/manifest.webmanifest"];
const PAGES = ["/", "/settings", "/errors", "/welcome"];

// The pages are kept with their scripts: a page first opened after an update must not run the old version's scripts.
// A redirect (first launch: / goes to /welcome) is not kept; page() then serves it fresh.
self.addEventListener("install", (e) => e.waitUntil((async () => {
  const cache = await caches.open(CACHE);
  await cache.addAll(SHELL);
  for (const url of PAGES) {
    const r = await fetch(url, { redirect: "manual" });
    if (r.ok && r.type === "basic") await cache.put(url, r);
  }
})()));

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
