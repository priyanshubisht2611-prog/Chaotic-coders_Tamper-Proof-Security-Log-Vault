// @vitest-environment jsdom
/**
 * A live reset_demo request is recorded on the server and, once approved,
 * archives the data folder, so neither the R shortcut nor the button may send
 * it without an explicit confirmation.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { ControlBar } from './ControlBar';
import { ResetRequestConfirmModal } from './ResetRequestConfirmModal';
import { useVaultStore } from '@/store/useVaultStore';
import { storeApiKey } from '@/services/session';
import { apiWindow, installFakeBackend, sessionRoute, statusBody, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForDemo, resetStoreForLive } from '@/test/storeHelpers';

const approval = {
  approval_id: 'ap-1',
  action: 'reset_demo',
  details: {},
  requested_by: 'bob',
  requested_at: '2026-12-22T10:00:00Z',
  expires_at: '2026-12-22T11:00:00Z',
  status: 'PENDING',
  decided_by: null,
  decided_at: null,
};

function liveOperatorBackend() {
  storeApiKey(TEST_KEYS.operator);
  return installFakeBackend({
    'GET /api/status': () => [200, statusBody([apiWindow(0, { status: 'TAMPERED' })])],
    'GET /api/session': sessionRoute,
    'POST /api/actions/request': () => [200, { success: true, approval }],
    'GET /api/actions/pending': () => [200, { success: true, pending: [approval] }],
  });
}

const renderBar = () =>
  render(
    <>
      <ControlBar />
      <ResetRequestConfirmModal />
    </>,
  );

const pressR = async () => {
  await act(async () => {
    fireEvent.keyDown(document.body, { key: 'r' });
  });
};

describe('reset in live mode', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('the R key opens the confirmation and sends no POST', async () => {
    const backend = liveOperatorBackend();
    await useVaultStore.getState().restoreSession();
    await useVaultStore.getState().fetchWindows();
    renderBar();

    await pressR();

    expect(screen.getByRole('dialog').textContent).toContain('reset_demo');
    expect(backend.calls.filter((c) => c.method === 'POST')).toHaveLength(0);
  });

  it('Cancel (or Escape) sends nothing', async () => {
    const backend = liveOperatorBackend();
    await useVaultStore.getState().restoreSession();
    renderBar();

    fireEvent.click(screen.getByRole('button', { name: /Request Reset/ }));
    expect(screen.getByRole('dialog')).toBeTruthy();
    act(() => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    });

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(backend.callsTo('POST', '/api/actions/request')).toHaveLength(0);
  });

  it('confirming sends exactly one reset_demo request', async () => {
    const backend = liveOperatorBackend();
    await useVaultStore.getState().restoreSession();
    renderBar();

    fireEvent.click(screen.getByRole('button', { name: /Request Reset/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send Reset Request' }));
    });

    const requests = backend.callsTo('POST', '/api/actions/request');
    expect(requests).toHaveLength(1);
    expect(requests[0].body).toMatchObject({ action: 'reset_demo' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(useVaultStore.getState().toastMessage).toMatch(/different admin must approve/);
  });
});

describe('reset with demo data', () => {
  beforeEach(() => resetStoreForDemo());
  afterEach(() => cleanup());

  it('the R key restores the demo data at once (nothing leaves the browser)', async () => {
    await useVaultStore.getState().fetchWindows();
    await useVaultStore.getState().runSimulation('tamper');
    expect(useVaultStore.getState().windows.some((w) => w.status === 'tampered')).toBe(true);
    renderBar();

    await pressR();

    expect(screen.queryByRole('dialog')).toBeNull();
    expect(useVaultStore.getState().windows.some((w) => w.status === 'tampered')).toBe(false);
  });
});
