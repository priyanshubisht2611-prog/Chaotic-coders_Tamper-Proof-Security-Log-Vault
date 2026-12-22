/**
 * Test helper: a tiny in-memory stand-in for the Flask API (docs/API.md).
 *
 * Each route is "METHOD /path" -> handler returning [status, body]. Every
 * request is recorded so tests can assert on the URL, headers and body.
 */
import { vi } from 'vitest';
import type { ApiStatusResponse, ApiWindow } from '@/services/apiClient';

export interface RecordedCall {
  method: string;
  path: string;
  query: URLSearchParams;
  headers: Record<string, string>;
  body: unknown;
}

export type Handler = (call: RecordedCall) => [number, unknown];

export function installFakeBackend(routes: Record<string, Handler>) {
  const calls: RecordedCall[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input), 'http://localhost');
    const call: RecordedCall = {
      method: (init.method ?? 'GET').toUpperCase(),
      path: url.pathname,
      query: url.searchParams,
      headers: { ...((init.headers as Record<string, string>) ?? {}) },
      body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined,
    };
    calls.push(call);
    const handler = routes[`${call.method} ${call.path}`];
    const [status, body] = handler ? handler(call) : [404, { success: false, error: 'Not found' }];
    return new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  vi.stubGlobal('fetch', fetchMock);
  return {
    calls,
    fetchMock,
    callsTo: (method: string, path: string) => calls.filter((c) => c.method === method && c.path === path),
  };
}

/** A window exactly as /api/status reports it. */
export function apiWindow(id: number, overrides: Partial<ApiWindow> = {}): ApiWindow {
  const hash = id.toString(16).padStart(64, 'a');
  return {
    window_id: id,
    status: 'INTACT',
    reason: 'Matches the on-chain anchor',
    // Like the backend: timestamp = seal time = the END of the window.
    timestamp: new Date(Date.UTC(2026, 11, 22, 10 + id)).toISOString().replace('.000', ''),
    window_start: new Date(Date.UTC(2026, 11, 22, 9 + id)).toISOString().replace('.000', ''),
    window_end: new Date(Date.UTC(2026, 11, 22, 10 + id)).toISOString().replace('.000', ''),
    num_lines: 16,
    hash_version: 2,
    sealed_hash: hash,
    recomputed_hash: hash,
    anchored_hash: hash,
    anchored: true,
    batch_id: 0,
    ...overrides,
  };
}

export function statusBody(windows: ApiWindow[], overrides: Partial<ApiStatusResponse> = {}): ApiStatusResponse {
  const count = (s: ApiWindow['status']) => windows.filter((w) => w.status === s).length;
  return {
    success: true,
    generated_at: '2026-12-22T12:00:00Z',
    window_seconds: 3600,
    chain: { connected: true, chain_id: 31337, address: '0xabc', reason: null },
    summary: {
      total: windows.length,
      intact: count('INTACT'),
      tampered: count('TAMPERED'),
      missing: count('MISSING'),
      pending_anchor: count('PENDING_ANCHOR'),
    },
    windows,
    ...overrides,
  };
}

/** Test-only keys, generated per run so nothing secret-looking is committed. */
export const TEST_KEYS = {
  admin: `test-admin-${Math.random().toString(36).slice(2)}`,
  admin2: `test-admin2-${Math.random().toString(36).slice(2)}`,
  operator: `test-operator-${Math.random().toString(36).slice(2)}`,
  viewer: `test-viewer-${Math.random().toString(36).slice(2)}`,
};

/** /api/session handler that knows the TEST_KEYS principals. */
export const sessionRoute: Handler = (call) => {
  const key = call.headers['X-API-Key'];
  const principals: Record<string, { principal: string; role: string }> = {
    [TEST_KEYS.admin]: { principal: 'alice', role: 'admin' },
    [TEST_KEYS.admin2]: { principal: 'carol', role: 'admin' },
    [TEST_KEYS.operator]: { principal: 'bob', role: 'operator' },
    [TEST_KEYS.viewer]: { principal: 'vera', role: 'viewer' },
  };
  const who = key ? principals[key] : undefined;
  return who ? [200, { success: true, ...who }] : [401, { success: false, error: 'Missing or unknown API key' }];
};
