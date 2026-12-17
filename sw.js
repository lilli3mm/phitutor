const CACHE_NAME = "phitutor-v29";

const APP_SHELL_URLS = [
  "/",
  "/manifest.json",
  "/logo-phitutor.png",
  "/icon-192.png",
  "/icon-512.png",
  "/favicon.ico"
];

const CDN_STATIC_URLS = [
  "https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css",
  "https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js",
  "https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js",
  "https://cdn.jsdelivr.net/npm/marked/marked.min.js",
  "https://cdn.jsdelivr.net/npm/mammoth@1.8.0/mammoth.browser.min.js",
  "https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:ital,wght@0,400;0,500;0,600;0,700;1,400&family=JetBrains+Mono:wght@400;500;600&display=swap"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(async (cache) => {
      await Promise.allSettled(
        APP_SHELL_URLS.map((url) => cache.add(new Request(url, { cache: "reload" })))
      );
      await Promise.allSettled(
        CDN_STATIC_URLS.map((url) => cache.add(new Request(url, { mode: "cors" })))
      );
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_NAME)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

function isCdnOrFontAsset(url) {
  return (
    url.hostname === "cdn.jsdelivr.net" ||
    url.hostname === "fonts.googleapis.com" ||
    url.hostname === "fonts.gstatic.com"
  );
}

function isNetworkFirstLocalAsset(url, req) {
  if (url.origin !== self.location.origin) return false;
  if (req.mode === "navigate") return true;
  const p = url.pathname;
  return (
    ["/", "/chat", "/teacher", "/admin", "/index.html", "/sw.js", "/manifest.json"].includes(p) ||
    p.startsWith("/exam/") ||
    p.endsWith(".html") ||
    p.endsWith(".js") ||
    p.endsWith(".css")
  );
}

function isStaticMediaAsset(url) {
  if (url.origin !== self.location.origin) return false;
  return (
    url.pathname === "/logo-phitutor.png" ||
    url.pathname === "/icon-192.png" ||
    url.pathname === "/icon-512.png" ||
    url.pathname === "/favicon.ico" ||
    url.pathname.startsWith("/images/") ||
    url.pathname.startsWith("/static/")
  );
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;

  const url = new URL(req.url);

  // Skip external AI / cloud API calls cleanly
  if (url.origin !== self.location.origin && !isCdnOrFontAsset(url)) {
    return;
  }

  // Network-First for all HTML, JS, CSS, JSON and App Shell navigations
  if (isNetworkFirstLocalAsset(url, req)) {
    event.respondWith(
      fetch(new Request(req, { cache: "no-store" }))
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            const cacheKey = req.mode === "navigate" ? "/" : req;
            caches.open(CACHE_NAME).then((cache) => cache.put(cacheKey, copy));
          }
          return res;
        })
        .catch(() =>
          caches.match(req).then((cached) => cached || (req.mode === "navigate" ? caches.match("/") : Response.error()))
        )
    );
    return;
  }

  // Network-First for dynamic local GET APIs (read-only cache fallback only for filters/stats)
  if (url.origin === self.location.origin && url.pathname.startsWith("/api/")) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          if (res && res.ok && url.pathname === "/api/quiz/filters") {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
          }
          return res;
        })
        .catch(() => {
          if (url.pathname === "/api/quiz/filters") {
            return caches.match(req).then((c) => c || Response.error());
          }
          return Response.error();
        })
    );
    return;
  }

  // Cache-first + stale-while-revalidate for static images & font/KaTeX CDNs
  if (isStaticMediaAsset(url) || isCdnOrFontAsset(url)) {
    event.respondWith(
      caches.match(req).then((cached) => {
        const networkPromise = fetch(req)
          .then((res) => {
            if (res && (res.ok || res.type === "opaque")) {
              const copy = res.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(req, copy));
            }
            return res;
          })
          .catch(() => null);

        if (cached) {
          event.waitUntil(networkPromise);
          return cached;
        }
        return networkPromise.then((res) => res || Response.error());
      })
    );
  }
});
