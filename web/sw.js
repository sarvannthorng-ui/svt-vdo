const CACHE_NAME = 'svt-vdo-cache-v6';
const STATIC_ASSETS = [
  '/',
  '/manifest.json',
  '/svt_icon.ico',
  '/apple-touch-icon.png',
  '/apple-touch-icon-precomposed.png',
  '/svt_icon.png',
  '/svt_logo.png',
  '/icon-192.png',
  '/icon-512.png',
  '/sidebar_art.webp'
];

self.addEventListener('install', (event) => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(STATIC_ASSETS).catch((err) => {
        console.warn('PWA cache prefetch note:', err);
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
  // Let all API and download requests bypass the service worker directly
  const url = event.request.url;
  if (url.includes('/api/') || url.includes('/downloads/')) {
    return;
  }

  // Network first strategy with cache fallback
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
