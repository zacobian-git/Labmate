/* LABCORE service worker: served at /sw.js (see app/routes/pwa.py).
 *
 * - Pages always come from the network. Lab data is never stored on the phone, which matters on shared
 *   lab phones. Without a connection the user gets the offline page instead of the browser's error page.
 * - CSS, scripts, icons and fonts are cached as they load, so a dropped connection still looks right.
 *
 * Bump VERSION when this file's caching rules change; old caches are then removed.
 */
const VERSION = 'lc-2026-12-20';
const SHELL = 'shell-' + VERSION;
const ASSETS = 'assets-' + VERSION;
const OFFLINE_URL = '/static/pwa/offline.html';
const PRECACHE = [OFFLINE_URL, '/static/pwa/offline.js', '/static/pwa/icon-192.png'];
const ASSET_HOSTS = ['cdn.jsdelivr.net', 'cdnjs.cloudflare.com', 'fonts.googleapis.com', 'fonts.gstatic.com', 'code.jquery.com'];
// Personal files: never cached
const PRIVATE_STATIC = ['/static/uploads/', '/static/profile_pics/'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(SHELL).then(cache => cache.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== SHELL && k !== ASSETS).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function isAsset(url) {
  if (url.origin === self.location.origin) {
    return url.pathname.startsWith('/static/') && !PRIVATE_STATIC.some(p => url.pathname.startsWith(p));
  }
  return ASSET_HOSTS.includes(url.hostname);
}

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);

  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(() => caches.match(OFFLINE_URL)));
    return;
  }

  if (isAsset(url)) {
    // Network first, so a deploy's new CSS shows at once; the cached copy covers a dropped connection
    event.respondWith(
      fetch(request).then(response => {
        if (response && (response.ok || response.type === 'opaque')) {
          const copy = response.clone();
          caches.open(ASSETS).then(cache => cache.put(request, copy));
        }
        return response;
      }).catch(() => caches.match(request))
    );
  }
  // Everything else (JSON, downloads, exports) goes straight to the network as usual
});
