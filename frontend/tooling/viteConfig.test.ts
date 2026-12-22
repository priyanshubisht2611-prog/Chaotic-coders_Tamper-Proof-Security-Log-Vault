import { describe, expect, it } from 'vitest';
import type { UserConfig, UserConfigFnObject } from 'vite';
import viteConfig, { DEV_SERVER_HOST } from '../vite.config';

function resolvedConfig(): UserConfig {
  return (viteConfig as UserConfigFnObject)({ mode: 'test', command: 'serve' }) as UserConfig;
}

describe('vite dev server', () => {
  it('listens on the loopback interface only by default', () => {
    // Regression: `host: true` exposed the dashboard and the /api proxy to the LAN.
    const server = resolvedConfig().server;
    expect(DEV_SERVER_HOST).toBe('127.0.0.1');
    expect(server?.host).toBe('127.0.0.1');
    expect(server?.port).toBe(3000);
  });

  it('still proxies /api to the Flask server on loopback', () => {
    const proxy = resolvedConfig().server?.proxy as Record<string, { target: string }>;
    expect(proxy['/api'].target).toBe('http://127.0.0.1:5000');
  });
});
