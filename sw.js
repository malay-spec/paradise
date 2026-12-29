// BankNifty AlgoEdge Pro — Service Worker (PWA & Offline Cache)
const CACHE_NAME = 'banknifty-algoedge-v3.3.3';
const ASSETS_TO_CACHE = [
  './',
  './index.html',
  './manifest.json',
  './css/main.css',
  './css/terminal.css',
  './css/strategies.css',
  './css/optionchain.css',
  './js/audioEffects.js',
  './js/state.js',
  './js/candleStructure.js',
  './js/chartEngine.js',
  './js/strikeAdvisor.js',
  './js/flashScalpSniper.js',
  './js/websocketClient.js',
  './js/optionChain.js',
  './js/paperBroker.js',
  './js/strategyEngine.js',
  './js/backtestEngine.js',
  './js/brokerBridge.js',
  './js/app.js',
  './assets/icon.svg',
  './assets/icon-192.png',
  './assets/icon-512.png'
];

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(ASSETS_TO_CACHE).catch((err) => {
        console.warn('SW pre-cache warning:', err);
      });
    })
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  // Only intercept same-origin HTTP(S) GET requests; never cache backend API calls or market snapshots
  if (event.request.method !== 'GET') return;
  let reqUrl;
  try {
    reqUrl = new URL(event.request.url);
  } catch (e) {
    return;
  }
  if (reqUrl.origin !== self.location.origin || reqUrl.pathname.includes('/api/') || reqUrl.pathname.includes('market_snapshot.json')) {
    return;
  }

  // Network-First Strategy: always fetch freshest active code from server, fallback to cache if offline
  event.respondWith(
    fetch(event.request)
      .then((networkResponse) => {
        if (networkResponse && networkResponse.status === 200) {
          const responseClone = networkResponse.clone();
          caches.open(CACHE_NAME).then((cache) => {
            cache.put(event.request, responseClone);
          });
        }
        return networkResponse;
      })
      .catch(async () => {
        // 1. Try matching with ignoreSearch to handle query params (?v=..., ?reload=..., etc.)
        const cached = await caches.match(event.request, { ignoreSearch: true });
        if (cached) return cached;

        // 2. Fallback to index.html for page navigation
        if (event.request.mode === 'navigate' || (event.request.headers && (event.request.headers.get('accept') || '').includes('text/html'))) {
          const indexCached = await caches.match('./index.html') || await caches.match('/index.html') || await caches.match('./');
          if (indexCached) return indexCached;
        }

        // 3. Fallback Response so Chrome never encounters unhandled TypeError/ERR_FAILED
        return new Response('Network unavailable and resource not in cache', {
          status: 503,
          statusText: 'Service Unavailable',
          headers: { 'Content-Type': 'text/plain' }
        });
      })
  );
});
