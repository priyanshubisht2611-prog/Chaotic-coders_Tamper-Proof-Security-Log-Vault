// @vitest-environment jsdom
/**
 * Regression: the global toast was always rendered with type="error", so
 * "Approved reset_demo (...); the backend executed it." appeared in a red toast
 * with a warning triangle. Every toast now carries its own type.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render } from '@testing-library/react';
import { useVaultStore } from './useVaultStore';
import { storeApiKey } from '@/services/session';
import { installFakeBackend, sessionRoute, statusBody, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';
import { Toast } from '@/shared/ui/Toast';

const pending = {
  approval_id: 'ap-1',
  action: 'reset_demo',
  details: {},
  requested_by: 'bob',
  requested_at: '2026-12-22T10:00:00Z',
  expires_at: '2026-12-22T11:00:00Z',
  status: 'PENDING' as const,
  decided_by: null,
  decided_at: null,
};

const toastState = () => {
  const { toastMessage, toastType } = useVaultStore.getState();
  return { toastMessage, toastType };
};

/** Render the store's toast the way App does and return its type attribute. */
function renderedToastType(): string | null {
  const { toastMessage, toastType } = useVaultStore.getState();
  const { container } = render(<Toast message={toastMessage} onClose={() => {}} type={toastType} />);
  return container.ownerDocument.querySelector('[data-toast-type]')?.getAttribute('data-toast-type') ?? null;
}

async function signedInAs(key: string, routes: Parameters<typeof installFakeBackend>[0]) {
  storeApiKey(key);
  const backend = installFakeBackend({
    'GET /api/session': sessionRoute,
    'GET /api/status': () => [200, statusBody([])],
    'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
    'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
    ...routes,
  });
  await useVaultStore.getState().restoreSession();
  return backend;
}

describe('toast type', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('an approved request is a success toast, not a red one', async () => {
    await signedInAs(TEST_KEYS.admin, {
      'POST /api/actions/approve': () => [
        200,
        { success: true, approval: { ...pending, status: 'APPROVED' }, result: { archived_to: 'x' } },
      ],
    });
    await useVaultStore.getState().approve('ap-1');
    expect(toastState()).toEqual({
      toastMessage: 'Approved reset_demo (ap-1); the backend executed it.',
      toastType: 'success',
    });
    expect(renderedToastType()).toBe('success');
  });

  it('a refused approval stays an error toast', async () => {
    await signedInAs(TEST_KEYS.admin, {
      'POST /api/actions/approve': () => [409, { success: false, error: 'Requester cannot approve their own request' }],
    });
    await useVaultStore.getState().approve('ap-1');
    expect(toastState()).toEqual({ toastMessage: 'Requester cannot approve their own request', toastType: 'error' });
    expect(renderedToastType()).toBe('error');
  });

  it('a rejected request is a success toast; a failed reject is an error', async () => {
    let ok = true;
    await signedInAs(TEST_KEYS.admin2, {
      'POST /api/actions/reject': () =>
        ok
          ? [200, { success: true, approval: { ...pending, status: 'REJECTED' } }]
          : [409, { success: false, error: 'Request already decided' }],
    });
    await useVaultStore.getState().reject('ap-1', 'not now');
    expect(toastState()).toEqual({ toastMessage: 'Rejected reset_demo (ap-1).', toastType: 'success' });
    ok = false;
    await useVaultStore.getState().reject('ap-1', 'not now');
    expect(toastState()).toEqual({ toastMessage: 'Request already decided', toastType: 'error' });
  });

  it('signing in shows a success toast', async () => {
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
      'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
    });
    await useVaultStore.getState().signIn(TEST_KEYS.admin);
    expect(toastState()).toEqual({ toastMessage: 'Signed in as alice (admin)', toastType: 'success' });
  });

  it('cloud sync: success is green, partial failure amber, an error red', async () => {
    let body: unknown = { success: true, configured: true, synced: 2, skipped: 1, failed: 0, message: '' };
    let status = 200;
    await signedInAs(TEST_KEYS.operator, { 'POST /api/cloud-sync': () => [status, body] });

    await useVaultStore.getState().cloudSync();
    expect(toastState()).toEqual({ toastMessage: 'Cloud sync: 2 uploaded, 1 skipped, 0 failed', toastType: 'success' });

    body = { success: true, configured: true, synced: 1, skipped: 0, failed: 1, message: '' };
    await useVaultStore.getState().cloudSync();
    expect(useVaultStore.getState().toastType).toBe('warning');

    status = 500;
    body = { success: false, error: 'S3 unavailable' };
    await useVaultStore.getState().cloudSync();
    expect(toastState()).toEqual({ toastMessage: 'S3 unavailable', toastType: 'error' });
  });

  it('missing sign-in is a warning, not an error', async () => {
    installFakeBackend({});
    await useVaultStore.getState().approve('ap-1');
    expect(useVaultStore.getState().toastType).toBe('warning');
  });

  it('setToastMessage defaults to info and takes an explicit type', () => {
    act(() => useVaultStore.getState().setToastMessage('Exported', 'success'));
    expect(toastState()).toEqual({ toastMessage: 'Exported', toastType: 'success' });
    act(() => useVaultStore.getState().setToastMessage('Plain note'));
    expect(useVaultStore.getState().toastType).toBe('info');
  });
});

describe('Toast component', () => {
  afterEach(() => cleanup());

  it('uses the success style (no warning triangle) for success and the red style for errors', () => {
    const { container, rerender } = render(<Toast message="Approved" onClose={() => {}} type="success" />);
    const card = () => container.ownerDocument.querySelector('[data-toast-type]') as HTMLElement;
    expect(card().getAttribute('data-toast-type')).toBe('success');
    expect(card().className).toContain('border-emerald-500/50');
    expect(card().querySelector('.text-emerald-400')).not.toBeNull();
    expect(card().querySelector('.text-\\[\\#e11d2e\\]')).toBeNull();

    rerender(<Toast message="Failed" onClose={() => {}} type="error" />);
    expect(card().getAttribute('data-toast-type')).toBe('error');
    expect(card().className).toContain('border-[#e11d2e]/60');
    expect(card().querySelector('.text-\\[\\#e11d2e\\]')).not.toBeNull();
  });
});
