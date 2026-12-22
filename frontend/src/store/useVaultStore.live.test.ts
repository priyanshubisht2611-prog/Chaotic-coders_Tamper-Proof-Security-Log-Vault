// @vitest-environment jsdom
/**
 * The store against a mocked Flask API: the server is the source of truth,
 * simulate-attack targets the chosen window, and nothing is deleted or reset
 * from the browser.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useVaultStore } from './useVaultStore';
import { getStoredApiKey, storeApiKey } from '@/services/session';
import { apiWindow, installFakeBackend, sessionRoute, statusBody, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';
import type { ApiWindow } from '@/services/apiClient';

/** A backend whose /api/status reflects attacks, like the real one. */
function liveBackend(initial: ApiWindow[]) {
  let windows = initial;
  const backend = installFakeBackend({
    'GET /api/status': () => [200, statusBody(windows)],
    'GET /api/session': sessionRoute,
    'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
    'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
    'POST /api/simulate-attack': (c) => {
      const requested = (c.body as { window_id?: number }).window_id;
      const intact = windows.filter((w) => w.status === 'INTACT');
      const target = requested ?? intact[intact.length - 1]?.window_id;
      if (target === undefined) return [409, { success: false, error: 'No window can be tampered' }];
      windows = windows.map((w) =>
        w.window_id === target ? { ...w, status: 'TAMPERED', recomputed_hash: 'ff'.repeat(32) } : w,
      );
      return [200, { success: true, window_id: target, line_index: 1 }];
    },
  });
  return backend;
}

describe('store in live mode', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => vi.unstubAllGlobals());

  it('loads windows once, with real timestamps and the chain state', async () => {
    const backend = liveBackend([apiWindow(0), apiWindow(1)]);
    await useVaultStore.getState().fetchWindows();
    const s = useVaultStore.getState();
    expect(backend.callsTo('GET', '/api/status')).toHaveLength(1);
    expect(s.windows.map((w) => w.start)).toEqual(['2026-12-22T09:00:00Z', '2026-12-22T10:00:00Z']);
    expect(s.chain.connected).toBe(true);
    expect(s.windowSeconds).toBe(3600);
    expect(s.hasLoaded).toBe(true);
  });

  it('an empty status sets the empty-state reason and is fetched only once', async () => {
    const backend = installFakeBackend({
      'GET /api/status': () => [200, statusBody([], { warning: 'No windows have been hashed yet' })],
    });
    await useVaultStore.getState().fetchWindows();
    expect(useVaultStore.getState().emptyReason).toBe('No windows have been hashed yet');
    expect(useVaultStore.getState().hasLoaded).toBe(true);
    expect(backend.callsTo('GET', '/api/status')).toHaveLength(1);
  });

  it('simulate attack asks for sign-in when nobody is signed in, and sends nothing', async () => {
    const backend = liveBackend([apiWindow(0)]);
    await useVaultStore.getState().fetchWindows();
    await useVaultStore.getState().triggerModification('tamper');
    expect(useVaultStore.getState().isSignInOpen).toBe(true);
    expect(backend.callsTo('POST', '/api/simulate-attack')).toHaveLength(0);
  });

  it('simulate attack without a selection lets the server choose, then shows the server window', async () => {
    storeApiKey(TEST_KEYS.operator);
    const backend = liveBackend([apiWindow(0), apiWindow(1), apiWindow(2)]);
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();

    await useVaultStore.getState().triggerModification('tamper');

    const [attack] = backend.callsTo('POST', '/api/simulate-attack');
    expect(attack.body).toEqual({});
    expect(attack.headers['X-API-Key']).toBe(TEST_KEYS.operator);
    const s = useVaultStore.getState();
    expect(s.selectedId).toBe(2);
    expect(s.windows.find((w) => w.id === 2)?.status).toBe('tampered');
    expect(s.windows.find((w) => w.id === 7)).toBeUndefined();
    expect(s.toastMessage).toContain('Window 2 tampered');
    // The backend alerts by itself; the UI must not send a second, possibly wrong, breach alert.
    expect(backend.callsTo('POST', '/api/breach-alert')).toHaveLength(0);
  });

  it('simulate attack sends the selected window id', async () => {
    storeApiKey(TEST_KEYS.operator);
    const backend = liveBackend([apiWindow(0), apiWindow(1), apiWindow(2)]);
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();
    useVaultStore.getState().setSelectedId(0);

    await useVaultStore.getState().triggerModification('tamper');

    expect(backend.callsTo('POST', '/api/simulate-attack')[0].body).toEqual({ window_id: 0 });
    expect(useVaultStore.getState().windows.find((w) => w.id === 0)?.status).toBe('tampered');
    expect(useVaultStore.getState().windows.find((w) => w.id === 2)?.status).toBe('intact');
  });

  it('does not claim the status was re-read when the re-read fails', async () => {
    storeApiKey(TEST_KEYS.operator);
    let statusCalls = 0;
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/status': () =>
        ++statusCalls === 1
          ? [200, statusBody([apiWindow(0), apiWindow(1)])]
          : [500, { success: false, error: 'boom' }],
      'POST /api/simulate-attack': () => [200, { success: true, window_id: 1, line_index: 0 }],
      'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();

    await useVaultStore.getState().triggerModification('tamper');

    const s = useVaultStore.getState();
    expect(s.error).toBe('boom');
    expect(s.toastMessage).toContain('could not be re-read (boom)');
    expect(s.toastMessage).not.toContain('Status re-read from the server');
    expect(s.events[0]).toMatchObject({ type: 'warning' });
  });

  it('explains a 404 from simulate-attack (backend not in demo mode)', async () => {
    storeApiKey(TEST_KEYS.operator);
    installFakeBackend({
      'GET /api/status': () => [200, statusBody([apiWindow(0)])],
      'GET /api/session': sessionRoute,
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();
    await useVaultStore.getState().triggerModification('tamper');
    expect(useVaultStore.getState().toastMessage).toMatch(/SENTINEL_DEMO_MODE=1/);
    expect(useVaultStore.getState().isModifying).toBe(false);
  });

  it('has no client-only delete in live mode', async () => {
    const backend = liveBackend([apiWindow(0)]);
    await useVaultStore.getState().fetchWindows();
    await useVaultStore.getState().triggerModification('delete');
    expect(useVaultStore.getState().windows[0].status).toBe('intact');
    expect(useVaultStore.getState().toastMessage).toMatch(/only for demo data/);
    expect(backend.calls.filter((c) => c.method === 'POST')).toHaveLength(0);
  });

  it('asking for a reset in live mode only opens the confirmation; nothing is sent', async () => {
    storeApiKey(TEST_KEYS.operator);
    const backend = installFakeBackend({
      'GET /api/status': () => [200, statusBody([apiWindow(0)])],
      'GET /api/session': sessionRoute,
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();

    await useVaultStore.getState().askResetDemo();

    expect(useVaultStore.getState().isResetConfirmOpen).toBe(true);
    expect(backend.callsTo('POST', '/api/actions/request')).toHaveLength(0);
  });

  it('asking for a reset without operator role opens sign-in, not the confirmation', async () => {
    const backend = installFakeBackend({ 'GET /api/status': () => [200, statusBody([apiWindow(0)])] });
    await useVaultStore.getState().askResetDemo();
    expect(useVaultStore.getState().isResetConfirmOpen).toBe(false);
    expect(useVaultStore.getState().isSignInOpen).toBe(true);
    expect(backend.calls.filter((c) => c.method === 'POST')).toHaveLength(0);
  });

  it('reset becomes a reset_demo approval request and leaves the windows untouched', async () => {
    storeApiKey(TEST_KEYS.operator);
    const approval = {
      approval_id: 'ap-7',
      action: 'reset_demo',
      details: {},
      requested_by: 'bob',
      requested_at: '2026-12-22T10:00:00Z',
      expires_at: '2026-12-22T11:00:00Z',
      status: 'PENDING',
      decided_by: null,
      decided_at: null,
    };
    const backend = installFakeBackend({
      'GET /api/status': () => [200, statusBody([apiWindow(0, { status: 'TAMPERED' })])],
      'GET /api/session': sessionRoute,
      'POST /api/actions/request': () => [200, { success: true, approval }],
      'GET /api/actions/pending': () => [200, { success: true, pending: [approval] }],
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();

    await useVaultStore.getState().resetDemo();

    expect(backend.callsTo('POST', '/api/actions/request')[0].body).toMatchObject({ action: 'reset_demo' });
    expect(useVaultStore.getState().windows[0].status).toBe('tampered');
    expect(useVaultStore.getState().approvals).toEqual([approval]);
    expect(useVaultStore.getState().toastMessage).toMatch(/different admin must approve/);
  });

  it('threat detections come only from /api/user-scores; errors show as unavailable', async () => {
    storeApiKey(TEST_KEYS.viewer);
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/user-scores': () => [
        200,
        { success: true, scores: [{ user: 'zed', score: 5, level: 'LOW', reasons: [] }], alerts: [] },
      ],
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchThreats();
    expect(useVaultStore.getState().threats?.scores.map((s) => s.user)).toEqual(['zed']);

    installFakeBackend({ 'GET /api/user-scores': () => [500, { success: false, error: 'scoring crashed' }] });
    await useVaultStore.getState().fetchThreats();
    expect(useVaultStore.getState().threats).toBeNull();
    expect(useVaultStore.getState().threatsError).toBe('scoring crashed');
  });

  it('threat detections need a signed-in viewer in live mode', async () => {
    const backend = installFakeBackend({});
    await useVaultStore.getState().fetchThreats();
    expect(useVaultStore.getState().threatsError).toMatch(/Sign in/);
    expect(backend.calls).toHaveLength(0);
  });
});

describe('sign-in flow', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => vi.unstubAllGlobals());

  it('a valid key is checked with /api/session, stored, and the role shown', async () => {
    const backend = liveBackend([]);
    useVaultStore.getState().setSignInOpen(true);
    await useVaultStore.getState().signIn(`  ${TEST_KEYS.admin}  `);
    const s = useVaultStore.getState();
    expect(s.session).toEqual({ principal: 'alice', role: 'admin' });
    expect(s.isSignInOpen).toBe(false);
    expect(getStoredApiKey()).toBe(TEST_KEYS.admin);
    expect(backend.callsTo('GET', '/api/session')[0].headers['X-API-Key']).toBe(TEST_KEYS.admin);
    // Panels that need a key are loaded right after sign-in.
    expect(backend.callsTo('GET', '/api/user-scores')).toHaveLength(1);
    expect(backend.callsTo('GET', '/api/actions/pending')).toHaveLength(1);
  });

  it('a rejected key is not stored', async () => {
    liveBackend([]);
    await expect(useVaultStore.getState().signIn('wrong-key')).rejects.toThrow('not accepted');
    expect(getStoredApiKey()).toBeNull();
    expect(useVaultStore.getState().session).toBeNull();
  });

  it('sign out forgets the key', async () => {
    liveBackend([]);
    await useVaultStore.getState().signIn(TEST_KEYS.operator);
    useVaultStore.getState().signOut();
    expect(getStoredApiKey()).toBeNull();
    expect(useVaultStore.getState().session).toBeNull();
  });

  it('a stored key that the backend no longer accepts is cleared on start-up', async () => {
    storeApiKey('revoked-key');
    liveBackend([]);
    await useVaultStore.getState().restoreSession();
    expect(getStoredApiKey()).toBeNull();
    expect(useVaultStore.getState().session).toBeNull();
  });
});

describe('approvals', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => vi.unstubAllGlobals());

  const pending = {
    approval_id: 'ap-9',
    action: 'reset_demo' as const,
    details: {},
    requested_by: 'bob',
    requested_at: '2026-12-22T10:00:00Z',
    expires_at: '2026-12-22T11:00:00Z',
    status: 'PENDING' as const,
    decided_by: null,
    decided_at: null,
  };

  it('an admin approving reset_demo re-reads the status from the server', async () => {
    let windows = [apiWindow(0, { status: 'TAMPERED' })];
    let queue = [pending];
    storeApiKey(TEST_KEYS.admin);
    const backend = installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/status': () => [200, statusBody(windows)],
      'GET /api/actions/pending': () => [200, { success: true, pending: queue }],
      'POST /api/actions/approve': () => {
        windows = [];
        queue = [];
        return [200, { success: true, approval: { ...pending, status: 'APPROVED' }, result: { archived_to: 'x' } }];
      },
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();
    await useVaultStore.getState().fetchApprovals();
    expect(useVaultStore.getState().approvals).toHaveLength(1);

    await useVaultStore.getState().approve('ap-9');

    expect(backend.callsTo('POST', '/api/actions/approve')[0].body).toEqual({ approval_id: 'ap-9' });
    expect(useVaultStore.getState().windows).toEqual([]);
    expect(useVaultStore.getState().approvals).toEqual([]);
  });

  it('shows the backend refusal (e.g. self-approval 409)', async () => {
    storeApiKey(TEST_KEYS.admin);
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/actions/pending': () => [200, { success: true, pending: [pending] }],
      'POST /api/actions/approve': () => [409, { success: false, error: 'Requester cannot approve their own request' }],
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().approve('ap-9');
    expect(useVaultStore.getState().toastMessage).toBe('Requester cannot approve their own request');
  });

  it('operators cannot approve (no request is sent)', async () => {
    storeApiKey(TEST_KEYS.operator);
    const backend = installFakeBackend({ 'GET /api/session': sessionRoute });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().approve('ap-9');
    expect(backend.callsTo('POST', '/api/actions/approve')).toHaveLength(0);
    expect(useVaultStore.getState().toastMessage).toMatch(/needs admin/);
  });

  it('reject sends the reason', async () => {
    storeApiKey(TEST_KEYS.admin2);
    const backend = installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
      'POST /api/actions/reject': () => [200, { success: true, approval: { ...pending, status: 'REJECTED' } }],
    });
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().reject('ap-9', 'not during the audit');
    expect(backend.callsTo('POST', '/api/actions/reject')[0].body).toEqual({
      approval_id: 'ap-9',
      reason: 'not during the audit',
    });
  });
});

describe('initBackendConnection', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('falls back to labelled demo data when the backend is unreachable', async () => {
    resetStoreForLive();
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await useVaultStore.getState().initBackendConnection();
    const s = useVaultStore.getState();
    expect(s.dataMode).toBe('demo');
    expect(s.isBackendConnected).toBe(false);
    expect(s.events[s.events.length - 1].message).toMatch(/DEMO data/);
  }, 10000);

  it('a backend answering 500 stays live and shows the error instead of demo data', async () => {
    resetStoreForLive();
    useVaultStore.setState({ dataMode: 'demo', isBackendConnected: false });
    installFakeBackend({
      'GET /api/status': () => [500, { success: false, error: 'Internal server error' }],
      'GET /api/llm-status': () => [200, { available: false, model: null }],
    });
    await useVaultStore.getState().initBackendConnection();
    const s = useVaultStore.getState();
    expect(s.dataMode).toBe('live');
    expect(s.repository.mode).toBe('live');
    expect(s.error).toBe('Internal server error');
    expect(s.windows).toEqual([]);
    expect(s.events.some((e) => /DEMO data/.test(e.message))).toBe(false);
  });

  it('a 401 from /api/status is shown as an error, not replaced by demo data', async () => {
    resetStoreForLive();
    installFakeBackend({ 'GET /api/status': () => [401, { success: false, error: 'Missing or unknown API key' }] });
    await useVaultStore.getState().initBackendConnection();
    expect(useVaultStore.getState().dataMode).toBe('live');
    expect(useVaultStore.getState().error).toMatch(/Not signed in or key not accepted/);
  });

  it('an unknown window status from the backend is an error, not demo data', async () => {
    resetStoreForLive();
    installFakeBackend({
      'GET /api/status': () => [200, statusBody([apiWindow(0, { status: 'WEIRD' as ApiWindow['status'] })])],
    });
    await useVaultStore.getState().initBackendConnection();
    expect(useVaultStore.getState().dataMode).toBe('live');
    expect(useVaultStore.getState().error).toMatch(/Unknown window status/);
    expect(useVaultStore.getState().windows).toEqual([]);
  });

  it('an empty non-JSON 500 (Vite proxy with Flask down) counts as unreachable', async () => {
    resetStoreForLive();
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 500 })));
    await useVaultStore.getState().initBackendConnection();
    expect(useVaultStore.getState().dataMode).toBe('demo');
    expect(useVaultStore.getState().isBackendConnected).toBe(false);
  }, 10000);

  it('uses the live repository and restores a stored session', async () => {
    resetStoreForLive();
    useVaultStore.setState({ dataMode: 'demo', isBackendConnected: false });
    storeApiKey(TEST_KEYS.viewer);
    const backend = installFakeBackend({
      'GET /api/status': () => [200, statusBody([apiWindow(0)])],
      'GET /api/llm-status': () => [200, { available: false, model: null }],
      'GET /api/session': sessionRoute,
      'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
      'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
    });
    await useVaultStore.getState().initBackendConnection();
    const s = useVaultStore.getState();
    expect(s.dataMode).toBe('live');
    expect(s.windows).toHaveLength(1);
    expect(s.session).toEqual({ principal: 'vera', role: 'viewer' });
    expect(backend.callsTo('GET', '/api/status')).toHaveLength(1);
  });
});
