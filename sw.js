// न्याय दर्पण — सर्विस वर्कर: ऐप-शेल ऑफ़लाइन, डेटा हमेशा पहले नेटवर्क से
const CACHE = 'nd-v4';
const SHELL = ['./', 'index.html', 'manifest.webmanifest', 'icon.svg', 'logo.svg', 'fonts/mukta-devanagari-400-normal.woff2', 'fonts/mukta-devanagari-600-normal.woff2', 'fonts/mukta-latin-400-normal.woff2', 'fonts/mukta-latin-600-normal.woff2', 'fonts/rozha-one-devanagari-400-normal.woff2', 'fonts/rozha-one-latin-400-normal.woff2'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  // नेटवर्क पहले; विफल होने पर कैश (ताकि ऑफ़लाइन भी पिछली ख़बरें दिखें)
  e.respondWith(
    fetch(e.request).then(r => {
      if (r.ok) { const copy = r.clone(); const key = url.pathname.includes('/data/') ? new Request(url.origin + url.pathname) : e.request; caches.open(CACHE).then(c => c.put(key, copy)); }
      return r;
    }).catch(() => caches.match(url.pathname.includes('/data/') ? new Request(url.origin + url.pathname) : e.request, {ignoreSearch: true}))
  );
});
