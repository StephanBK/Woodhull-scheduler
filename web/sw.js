// Keeps the page on the device, so that it opens without a connection.
// The plan itself is kept by app.js. The server always comes first.
const C = 'woodhull-v2';
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(C).then(async c => { await c.add('/app.js'); const r = await fetch('/installer/page'); if (!r.ok) throw 0; await c.put('/page', r); })); });
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== C).map(x => caches.delete(x)))).then(() => clients.claim())));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/')) return;
  const page = e.request.mode === 'navigate', key = page ? '/page' : e.request;
  const own = u.origin === location.origin;
  if (!own && !/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)) return;
  if (page && !/^\/(hospital|installer|inovues)\//.test(u.pathname)) return;
  e.respondWith((async () => {
    const c = await caches.open(C);
    try {
      const r = await fetch(e.request, own ? { signal: AbortSignal.timeout(6000) } : {});
      if (r.ok || r.type === 'opaque') c.put(key, r.clone());
      else if (r.status >= 500) throw 0;
      return r;
    } catch (x) { const o = await c.match(key); if (o) return o; throw x; }
  })());
});
