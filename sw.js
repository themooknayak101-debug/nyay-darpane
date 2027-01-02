// न्याय दर्पण — सर्विस वर्कर: ऐप-शेल ऑफ़लाइन, डेटा हमेशा पहले नेटवर्क से
const CACHE = 'nd-v8';
const SHELL = ['./', 'index.html', 'poster.js', 'manifest.webmanifest', 'icon.svg', 'logo.svg', 'icons/icon-192.png', 'icons/badge-96.png', 'fonts/mukta-devanagari-400-normal.woff2', 'fonts/mukta-devanagari-600-normal.woff2', 'fonts/mukta-latin-400-normal.woff2', 'fonts/mukta-latin-600-normal.woff2', 'fonts/rozha-one-devanagari-400-normal.woff2', 'fonts/rozha-one-latin-400-normal.woff2'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
// इसी पते पर दूसरे ऐप (trend-radar) भी हैं, इसलिए सिर्फ़ अपने 'nd-' वाले पुराने cache हटाते हैं
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('nd-') && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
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

/* सूचना पर दबाना: “पढ़ें” सीधे मूल ख़बर खोलता है, बाक़ी ऐप में सिर्फ़ नई ख़बरें दिखाता है */
self.addEventListener('notificationclick', e => {
  e.notification.close();
  if ((e.notification.data || {}).up) { // ऐप का अपडेट: खुली खिड़की ख़ुद को अपडेट करती है, नहीं तो ऐप खुलकर करता है
    e.waitUntil(self.clients.matchAll({type: 'window'}).then(async cs => {
      const c = cs.find(x => x.url.startsWith(self.registration.scope));
      if (c) { try { await c.focus(); } catch (_) {} c.postMessage({up: 1}); return; }
      return self.clients.openWindow(new URL('./#up=1', self.registration.scope).href);
    })); return;
  }
  const d = e.notification.data || {}, ids = (d.ids || []).slice(0, 20);
  if (e.action === 'read' && /^https?:/.test(d.url || '')) { e.waitUntil(self.clients.openWindow(d.url)); return; }
  e.waitUntil(self.clients.matchAll({type: 'window'}).then(async cs => {
    const c = cs.find(x => x.url.startsWith(self.registration.scope));
    if (c) { try { await c.focus(); } catch (_) {} if (ids.length) c.postMessage({fresh: ids}); return; }
    return self.clients.openWindow(new URL(ids.length ? './#new=' + ids.join(',') : './', self.registration.scope).href);
  }));
});

/* ऐप बंद हो तब भी (Android, इंस्टॉल ऐप) ब्राउज़र समय-समय पर यह चलाता है: नया संस्करण हो तो एक बार सूचना */
async function appCheck() {
  const c = await caches.open(CACHE), page = await c.match('./'), had = ((page ? await page.text() : '').match(/name="app-version" content="([^"]+)"/) || [])[1];
  const v = (await (await fetch('data/version.json?_=' + Date.now(), {cache: 'no-store'})).json()).v, noted = await c.match('__noted');
  if (!had || had === 'dev' || !v || v === had || noted && await noted.text() === v) return;
  if ((await self.clients.matchAll({type: 'window'})).length) return; // खुला ऐप ख़ुद बताता है
  await self.registration.showNotification('न्याय दर्पण का नया संस्करण आया है', {lang: 'hi', icon: 'icons/icon-192.png', badge: 'icons/badge-96.png', tag: 'nd-up', body: 'अपडेट करने के लिए दबाएँ।', data: {up: 1}, actions: [{action: 'up', title: 'अपडेट करें'}]});
  await c.put('__noted', new Response(v));
}
self.addEventListener('periodicsync', e => { if (e.tag === 'nd-update') e.waitUntil(appCheck().catch(() => {})); });
