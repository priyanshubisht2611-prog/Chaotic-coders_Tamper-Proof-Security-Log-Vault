import { describe, expect, it } from 'vitest';
import fs from 'fs';
import path from 'path';
import { injectServiceWorkerConfig } from './swConfig';

const SW_SOURCE = fs.readFileSync(path.resolve(__dirname, '../public/firebase-messaging-sw.js'), 'utf-8');
const PKG = JSON.parse(fs.readFileSync(path.resolve(__dirname, '../package.json'), 'utf-8')) as {
  dependencies: Record<string, string>;
};

describe('service worker build injection', () => {
  it('pins the CDN scripts to the installed firebase version', () => {
    const out = injectServiceWorkerConfig(SW_SOURCE, {}, '13.5.1');
    expect(out).toContain('const FIREBASE_SDK_VERSION = "13.5.1"');
    expect(out).not.toContain('10.14.1');
    expect(out).not.toContain('__FIREBASE_SDK_VERSION__');
  });

  it('the version used matches the major declared in package.json', () => {
    const declaredMajor = PKG.dependencies.firebase.replace(/^[^\d]*/, '').split('.')[0];
    const installed = JSON.parse(
      fs.readFileSync(path.resolve(__dirname, '../node_modules/firebase/package.json'), 'utf-8'),
    ) as { version: string };
    expect(installed.version.split('.')[0]).toBe(declaredMajor);
  });

  it('injects the Firebase web config from VITE_FIREBASE_* values', () => {
    const out = injectServiceWorkerConfig(SW_SOURCE, { VITE_FIREBASE_PROJECT_ID: 'demo-project' }, '13.5.1');
    expect(out).toContain('"projectId":"demo-project"');
    expect(out).not.toContain('self.__FIREBASE_SW_CONFIG__');
  });

  it('loads CDN scripts only inside the "Firebase configured" branch', () => {
    const guard = SW_SOURCE.indexOf('if (firebaseConfig.projectId');
    const firstImport = SW_SOURCE.indexOf('importScripts(');
    expect(guard).toBeGreaterThan(-1);
    expect(firstImport).toBeGreaterThan(guard);
  });
});
