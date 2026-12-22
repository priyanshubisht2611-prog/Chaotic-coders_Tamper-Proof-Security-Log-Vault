/// <reference types="vitest" />
import { defineConfig, loadEnv, Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'path';
import fs from 'fs';
import { injectServiceWorkerConfig, FirebaseEnv } from './tooling/swConfig';

const SW_FILE = 'firebase-messaging-sw.js';

/** Interface the dev server listens on by default (see `server.host` below). */
export const DEV_SERVER_HOST = '127.0.0.1';

/** Version of the firebase package actually installed (see tooling/swConfig.ts for why). */
function installedFirebaseVersion(): string {
  const pkg = JSON.parse(
    fs.readFileSync(path.resolve(__dirname, 'node_modules/firebase/package.json'), 'utf-8'),
  ) as { version: string };
  return pkg.version;
}

/** Fills the placeholders in public/firebase-messaging-sw.js in dev and in the build output. */
function firebaseServiceWorker(env: FirebaseEnv): Plugin {
  return {
    name: 'inject-firebase-sw-config',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (req.url !== `/${SW_FILE}`) return next();
        const source = fs.readFileSync(path.resolve(__dirname, 'public', SW_FILE), 'utf-8');
        res.setHeader('Content-Type', 'application/javascript; charset=utf-8');
        res.setHeader('Service-Worker-Allowed', '/');
        res.end(injectServiceWorkerConfig(source, env, installedFirebaseVersion()));
      });
    },
    closeBundle() {
      const built = path.resolve(__dirname, 'dist', SW_FILE);
      if (!fs.existsSync(built)) return;
      const source = fs.readFileSync(built, 'utf-8');
      fs.writeFileSync(built, injectServiceWorkerConfig(source, env, installedFirebaseVersion()), 'utf-8');
    },
  };
}

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_');

  return {
    plugins: [react(), firebaseServiceWorker(env)],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      port: 3000,
      // Loopback only: the dev server proxies every /api route to Flask, so listening
      // on all interfaces would expose the dashboard and the API to the network.
      // Opt in to LAN access deliberately with `npm run dev -- --host`.
      host: DEV_SERVER_HOST,
      proxy: {
        // Flask backend (backend/dashboard_app.py) on port 5000
        '/api': {
          target: 'http://127.0.0.1:5000',
          changeOrigin: true,
          secure: false,
        },
      },
    },
    build: {
      // Flask serves frontend/dist; start each build clean so old bundles are not served.
      emptyOutDir: true,
    },
    test: {
      globals: true,
      environment: 'node',
      setupFiles: ['./src/test/setup.ts'],
      // Component tests opt in with `// @vitest-environment jsdom` at the top of the file.
    },
  };
});
