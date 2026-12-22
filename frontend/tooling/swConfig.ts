/**
 * Build-time helper for public/firebase-messaging-sw.js.
 *
 * A service worker cannot read import.meta.env, so the Vite plugin in
 * vite.config.ts fills in two placeholders: the Firebase web config from
 * VITE_FIREBASE_* and the installed firebase SDK version (so the worker's
 * CDN scripts match the major version bundled into the app).
 */
export type FirebaseEnv = Record<string, string | undefined>;

export function firebaseSwConfig(env: FirebaseEnv) {
  return {
    apiKey: env.VITE_FIREBASE_API_KEY || '',
    authDomain: env.VITE_FIREBASE_AUTH_DOMAIN || '',
    projectId: env.VITE_FIREBASE_PROJECT_ID || '',
    storageBucket: env.VITE_FIREBASE_STORAGE_BUCKET || '',
    messagingSenderId: env.VITE_FIREBASE_MESSAGING_SENDER_ID || '',
    appId: env.VITE_FIREBASE_APP_ID || '',
  };
}

/** Replace every occurrence (String.replace with a string only replaces the first). */
const replaceAll = (text: string, token: string, value: string) => text.split(token).join(value);

export function injectServiceWorkerConfig(source: string, env: FirebaseEnv, sdkVersion: string): string {
  const withConfig = replaceAll(source, 'self.__FIREBASE_SW_CONFIG__', JSON.stringify(firebaseSwConfig(env)));
  return replaceAll(withConfig, "'__FIREBASE_SDK_VERSION__'", JSON.stringify(sdkVersion));
}
