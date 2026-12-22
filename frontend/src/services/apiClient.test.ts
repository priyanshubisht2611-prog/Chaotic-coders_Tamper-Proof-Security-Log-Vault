// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ApiError,
  fetchAuditTrail,
  fetchFcmStatus,
  isBackendUnreachable,
  sendRiskAlerts,
  fetchSession,
  fetchStatus,
  sendPushAlert,
  simulateAttack,
  triggerCloudSync,
} from './apiClient';
import { clearStoredApiKey, storeApiKey } from './session';
import { installFakeBackend, statusBody, TEST_KEYS } from '@/test/fakeBackend';

describe('apiClient', () => {
  beforeEach(() => clearStoredApiKey());
  afterEach(() => vi.unstubAllGlobals());

  it('sends the stored key in the X-API-Key header, never in the URL', async () => {
    const backend = installFakeBackend({ 'GET /api/status': () => [200, statusBody([])] });
    storeApiKey(TEST_KEYS.viewer);
    await fetchStatus();
    const [call] = backend.calls;
    expect(call.headers['X-API-Key']).toBe(TEST_KEYS.viewer);
    expect(String(backend.fetchMock.mock.calls[0][0])).not.toContain(TEST_KEYS.viewer);
  });

  it('sends no X-API-Key header when nobody is signed in', async () => {
    const backend = installFakeBackend({ 'GET /api/status': () => [200, statusBody([])] });
    await fetchStatus();
    expect(backend.calls[0].headers['X-API-Key']).toBeUndefined();
  });

  it('an explicit key overrides the stored one (used to validate a new key)', async () => {
    const backend = installFakeBackend({
      'GET /api/session': () => [200, { success: true, principal: 'bob', role: 'operator' }],
    });
    storeApiKey(TEST_KEYS.viewer);
    await fetchSession(TEST_KEYS.operator);
    expect(backend.calls[0].headers['X-API-Key']).toBe(TEST_KEYS.operator);
  });

  it('turns HTTP errors into ApiError with the backend message and status', async () => {
    installFakeBackend({ 'GET /api/session': () => [401, { success: false, error: 'Missing or unknown API key' }] });
    const err = await fetchSession('nope').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(401);
    expect((err as ApiError).message).toBe('Missing or unknown API key');
  });

  it('treats a 200 response with success:false as a failure', async () => {
    installFakeBackend({
      'POST /api/cloud-sync': () => [
        200,
        { success: false, configured: false, error: 'Cloud sync is not configured (set SENTINEL_S3_BUCKET)' },
      ],
    });
    await expect(triggerCloudSync()).rejects.toThrow('Cloud sync is not configured');
  });

  it('reports an unreachable backend as status 0', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    const err = (await fetchStatus().catch((e: unknown) => e)) as ApiError;
    expect(err.status).toBe(0);
    expect(err.message).toBe('Backend unreachable');
  });

  it('marks JSON errors as coming from the backend, but not empty or HTML replies', async () => {
    installFakeBackend({ 'GET /api/status': () => [500, { success: false, error: 'Internal server error' }] });
    const fromApi = await fetchStatus().catch((e: unknown) => e);
    expect(isBackendUnreachable(fromApi)).toBe(false);

    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 500 })));
    const fromProxy = (await fetchStatus().catch((e: unknown) => e)) as ApiError;
    expect(fromProxy.status).toBe(500);
    expect(isBackendUnreachable(fromProxy)).toBe(true);

    vi.stubGlobal('fetch', vi.fn(async () => new Response('<!doctype html>', { status: 200 })));
    expect(isBackendUnreachable(await fetchStatus().catch((e: unknown) => e))).toBe(true);

    expect(isBackendUnreachable(new Error('not an ApiError'))).toBe(false);
  });

  it('fetchFcmStatus and sendRiskAlerts use the documented routes with the key', async () => {
    storeApiKey(TEST_KEYS.operator);
    const backend = installFakeBackend({
      'GET /api/fcm-status': () => [200, { success: true, fcm_available: false, registered_devices: 2 }],
      'POST /api/risk-alerts': () => [
        200,
        {
          success: true,
          high_risk_users: 1,
          detections: 0,
          alerted: [{ key: 'risk:bob', summary: 'High-risk user bob (score 80)' }],
          sent: 0,
          duplicates: 0,
          rate_limited: 0,
          fcm_available: false,
        },
      ],
    });
    await expect(fetchFcmStatus()).resolves.toMatchObject({ registered_devices: 2 });
    await expect(sendRiskAlerts()).resolves.toMatchObject({ high_risk_users: 1 });
    expect(backend.calls.map((c) => `${c.method} ${c.path}`)).toEqual(['GET /api/fcm-status', 'POST /api/risk-alerts']);
    expect(backend.calls.every((c) => c.headers['X-API-Key'] === TEST_KEYS.operator)).toBe(true);
  });

  it('simulateAttack sends the chosen window id, or an empty body for the server default', async () => {
    const backend = installFakeBackend({
      'POST /api/simulate-attack': (c) => [
        200,
        { success: true, window_id: (c.body as { window_id?: number }).window_id ?? 9, line_index: 2 },
      ],
    });
    await expect(simulateAttack(3)).resolves.toMatchObject({ window_id: 3 });
    await expect(simulateAttack()).resolves.toMatchObject({ window_id: 9 });
    expect(backend.calls.map((c) => c.body)).toEqual([{ window_id: 3 }, {}]);
  });

  it('sendPushAlert fails when the backend did not actually send (200 + success:false)', async () => {
    installFakeBackend({
      'POST /api/send-alert': () => [
        200,
        { success: false, message: 'Firebase Admin SDK not configured on backend. Notification not sent.' },
      ],
    });
    await expect(sendPushAlert({ title: 't', body: 'b', severity: 'test' })).rejects.toThrow(
      'Firebase Admin SDK not configured',
    );
  });

  it('sendPushAlert fails when success is true but nothing was sent', async () => {
    installFakeBackend({ 'POST /api/send-alert': () => [200, { success: true, sent: 0, message: 'sent to 0/1' }] });
    await expect(sendPushAlert({ title: 't', body: 'b', severity: 'test' })).rejects.toThrow('sent to 0/1');
  });

  it('sendPushAlert resolves when at least one device received it', async () => {
    installFakeBackend({ 'POST /api/send-alert': () => [200, { success: true, sent: 1, message: 'ok' }] });
    await expect(sendPushAlert({ title: 't', body: 'b', severity: 'test' })).resolves.toMatchObject({ sent: 1 });
  });

  it('fetchAuditTrail passes the limit as a query parameter', async () => {
    const backend = installFakeBackend({ 'GET /api/audit': () => [200, { success: true, entries: [] }] });
    await fetchAuditTrail(25);
    expect(backend.calls[0].query.get('limit')).toBe('25');
  });
});
