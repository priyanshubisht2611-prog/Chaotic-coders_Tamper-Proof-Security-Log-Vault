/**
 * firebase-messaging-sw.js — Service Worker for Sentinel Vault push notifications.
 *
 * Served from /firebase-messaging-sw.js. It shows breach alerts while the tab is
 * closed or in the background.
 *
 * Service workers cannot read import.meta.env, so vite.config.ts (via
 * tooling/swConfig.ts) fills in two placeholders below when it serves (dev) or
 * copies (build) this file:
 *   - the Firebase web config, from the VITE_FIREBASE_* values in .env.local
 *   - the installed `firebase` package version, so this worker loads the same
 *     SDK version as the app bundle
 * The app only registers this worker when Firebase is configured
 * (src/services/firebase.ts), and nothing is downloaded from the CDN unless a
 * projectId is set.
 */

const FIREBASE_SDK_VERSION = '__FIREBASE_SDK_VERSION__';

const firebaseConfig = self.__FIREBASE_SW_CONFIG__ || {
  apiKey: '',
  authDomain: '',
  projectId: '',
  storageBucket: '',
  messagingSenderId: '',
  appId: '',
};

if (firebaseConfig.projectId && !FIREBASE_SDK_VERSION.startsWith('__')) {
  importScripts(`https://www.gstatic.com/firebasejs/${FIREBASE_SDK_VERSION}/firebase-app-compat.js`);
  importScripts(`https://www.gstatic.com/firebasejs/${FIREBASE_SDK_VERSION}/firebase-messaging-compat.js`);

  firebase.initializeApp(firebaseConfig);
  const messaging = firebase.messaging();

  messaging.onBackgroundMessage((payload) => {
    const title = (payload.notification && payload.notification.title) || 'Sentinel Vault alert';
    const options = {
      body:
        (payload.notification && payload.notification.body) ||
        'An integrity problem was detected in the security log vault.',
      icon: '/icon-192.png',
      badge: '/icon-192.png',
      tag: 'sentinel-vault-alert',
      renotify: true,
      data: Object.assign({ url: self.location.origin }, payload.data || {}),
      actions: [
        { action: 'investigate', title: 'Investigate' },
        { action: 'dismiss', title: 'Dismiss' },
      ],
    };
    self.registration.showNotification(title, options);
  });

  self.addEventListener('notificationclick', (event) => {
    event.notification.close();
    if (event.action === 'dismiss') return;

    const targetUrl = (event.notification.data && event.notification.data.url) || self.location.origin;
    event.waitUntil(
      clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
        for (const client of clientList) {
          if (client.url.startsWith(self.location.origin) && 'focus' in client) {
            return client.focus();
          }
        }
        if (clients.openWindow) return clients.openWindow(targetUrl);
        return undefined;
      }),
    );
  });
} else {
  console.warn('[sentinel-sw] Firebase not configured: background push disabled.');
}
