// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { NotificationPanel } from './NotificationPanel';
import { useVaultStore } from '@/store/useVaultStore';
import { storeApiKey } from '@/services/session';
import { installFakeBackend, sessionRoute, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';

const firebaseState = vi.hoisted(() => ({ configured: true }));
vi.mock('@/services/firebase', () => ({
  isFirebaseConfigured: () => firebaseState.configured,
  requestNotificationPermission: vi.fn(async () => 'test-fcm-token-0123456789abcdef'),
  onForegroundMessage: () => () => {},
  getNotificationPermission: () => 'granted',
}));
const alarm = vi.hoisted(() => ({ active: false }));
vi.mock('@/services/alarm', () => ({
  startAlarm: vi.fn(() => {
    alarm.active = true;
  }),
  stopAlarm: vi.fn(() => {
    alarm.active = false;
  }),
  playAlertBeep: vi.fn(),
  isAlarmActive: () => alarm.active,
}));

describe('NotificationPanel', () => {
  beforeEach(async () => {
    resetStoreForLive();
    firebaseState.configured = true;
    alarm.active = false;
    storeApiKey(TEST_KEYS.operator);
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const enablePush = async () => {
    await useVaultStore.getState().restoreSession();
    render(<NotificationPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Alert & Siren Control/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Enable' }));
    await screen.findByText('Device registered for push notifications.');
  };

  it('reports a test alert as NOT sent when the backend says success:false', async () => {
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'POST /api/register-fcm-token': () => [200, { success: true, message: 'Device registered for push notifications.' }],
      'POST /api/send-alert': () => [
        200,
        { success: false, message: 'Firebase Admin SDK not configured on backend. Notification not sent.' },
      ],
    });
    await enablePush();
    fireEvent.click(screen.getByRole('button', { name: /Test Push/ }));
    expect(
      await screen.findByText(/Test alert not sent: Firebase Admin SDK not configured/),
    ).toBeTruthy();
  });

  it('reports success only when the backend delivered it', async () => {
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'POST /api/register-fcm-token': () => [200, { success: true, message: 'Device registered for push notifications.' }],
      'POST /api/send-alert': () => [200, { success: true, sent: 1, message: 'Notification sent to 1/1 device(s).' }],
    });
    await enablePush();
    fireEvent.click(screen.getByRole('button', { name: /Test Push/ }));
    expect(await screen.findByText('Notification sent to 1/1 device(s).')).toBeTruthy();
  });

  it('does not offer push when Firebase is not configured', async () => {
    firebaseState.configured = false;
    installFakeBackend({ 'GET /api/session': sessionRoute });
    render(<NotificationPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Alert & Siren Control/ }));
    expect(screen.getByText(/Firebase not configured/)).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Enable' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('never starts the siren on its own while muted', async () => {
    installFakeBackend({});
    useVaultStore.setState({
      soundEnabled: false,
      windows: [
        {
          id: 0,
          start: null,
          end: null,
          status: 'tampered',
          reason: null,
          numLines: 1,
          hashVersion: 2,
          sealedHash: 'a',
          recomputedHash: 'b',
          anchoredHash: 'a',
          anchored: true,
          batchId: 0,
        },
      ],
    });
    render(<NotificationPanel />);
    expect(alarm.active).toBe(false);
  });

  const riskBody = (overrides: Record<string, unknown>) => ({
    success: true,
    high_risk_users: 1,
    detections: 1,
    alerted: [
      { key: 'risk:bob', summary: 'High-risk user bob (score 80)' },
      { key: 'attack:BRUTE_FORCE', summary: 'Brute Force: 12 failures' },
    ],
    sent: 0,
    duplicates: 0,
    rate_limited: 0,
    fcm_available: true,
    ...overrides,
  });

  const openPanel = async () => {
    await useVaultStore.getState().restoreSession();
    render(<NotificationPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Alert & Siren Control/ }));
  };

  it('shows whether the server can push, from /api/fcm-status', async () => {
    const backend = installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/fcm-status': () => [200, { success: true, fcm_available: false, registered_devices: 3 }],
    });
    await openPanel();
    expect(await screen.findByText(/Not configured on the server .* 3 registered devices/)).toBeTruthy();
    expect(backend.callsTo('GET', '/api/fcm-status')[0].headers['X-API-Key']).toBe(TEST_KEYS.operator);
  });

  it('asks for sign-in instead of calling /api/fcm-status when signed out', async () => {
    sessionStorage.clear();
    const backend = installFakeBackend({ 'GET /api/session': sessionRoute });
    await openPanel();
    expect(screen.getByTestId('fcm-status').textContent).toMatch(/Sign in/);
    expect(backend.callsTo('GET', '/api/fcm-status')).toHaveLength(0);
  });

  it('a risk summary is reported as pushed only when a device received it', async () => {
    let sent = 0;
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/fcm-status': () => [200, { success: true, fcm_available: false, registered_devices: 0 }],
      'POST /api/risk-alerts': () => [200, riskBody({ sent, fcm_available: sent > 0 })],
    });
    await openPanel();
    fireEvent.click(screen.getByRole('button', { name: /Push Risks/ }));
    expect(await screen.findByText(/push is not configured on the server: nothing was sent/)).toBeTruthy();

    sent = 2;
    fireEvent.click(screen.getByRole('button', { name: /Push Risks/ }));
    expect(await screen.findByText('Risk summary (2 risks) pushed to 2 device(s).')).toBeTruthy();
  });

  it('viewers cannot push risk alerts', async () => {
    storeApiKey(TEST_KEYS.viewer);
    const backend = installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/fcm-status': () => [200, { success: true, fcm_available: true, registered_devices: 1 }],
    });
    await openPanel();
    const button = screen.getByRole('button', { name: /Push Risks/ }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(backend.callsTo('POST', '/api/risk-alerts')).toHaveLength(0);
  });
});
