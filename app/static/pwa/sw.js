/* LABCORE service worker: served at /sw.js (see app/routes/pwa.py).
 *
 * - Pages always come from the network. Lab data is never stored on the phone, which matters on shared
 *   lab phones. Without a connection the user gets the offline page instead of the browser's error page.
 * - LABCORE's own CSS, scripts and icons are cached as they load. Requests to other sites are not touched.
 *
 * Bump VERSION when this file's caching rules change; old caches are then removed.
 */
const VERSION = 'lc-2026-12-20b';
const SHELL = 'shell-' + VERSION;
const ASSETS = 'assets-' + VERSION;
const OFFLINE_URL = '/static/pwa/offline.html';
const PRECACHE = [OFFLINE_URL, '/static/pwa/offline.js', '/static/pwa/icon-192.png'];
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
  return url.pathname.startsWith('/static/') && !PRIVATE_STATIC.some(p => url.pathname.startsWith(p));
}

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  // Other sites (Bootstrap, Font Awesome, fonts, Razorpay) are left to the browser. A fetch from this worker
  // would be checked against LABCORE's Content-Security-Policy connect-src, which does not list those CDNs,
  // so the page would lose its styles.
  if (url.origin !== self.location.origin) return;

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
