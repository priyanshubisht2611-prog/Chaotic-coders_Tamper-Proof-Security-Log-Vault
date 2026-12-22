// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { Timeline } from './Timeline';
import { useVaultStore } from '@/store/useVaultStore';
import { installFakeBackend, statusBody } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';

// Push notifications are not part of this test.
vi.mock('@/services/firebase', () => ({
  isFirebaseConfigured: () => false,
  requestNotificationPermission: vi.fn(),
  onForegroundMessage: () => () => {},
  getNotificationPermission: () => 'default',
}));

describe('Timeline with an empty /api/status', () => {
  beforeEach(() => resetStoreForLive());
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('shows the backend reason and does not keep re-fetching', async () => {
    const backend = installFakeBackend({
      'GET /api/status': () => [200, statusBody([], { warning: 'No windows have been hashed yet. Run hash_windows.py' })],
    });
    await act(() => useVaultStore.getState().fetchWindows());
    render(<Timeline />);

    expect(screen.getByText('No sealed windows yet')).toBeTruthy();
    expect(screen.getByText(/Run hash_windows.py/)).toBeTruthy();

    // Give any effect a chance to loop.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(backend.callsTo('GET', '/api/status')).toHaveLength(1);

    // "Check again" fetches exactly once more.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    });
    expect(backend.callsTo('GET', '/api/status')).toHaveLength(2);
  });

  it('describes the real design: chained SHA-256 windows anchored in Merkle batches', async () => {
    installFakeBackend({ 'GET /api/status': () => [200, statusBody([], { window_seconds: 30 })] });
    await act(() => useVaultStore.getState().fetchWindows());
    render(<Timeline />);
    const text = document.body.textContent ?? '';
    expect(text).toContain('windows of 30 s');
    expect(text).toContain('Merkle batches');
    expect(text).not.toMatch(/independent/i);
    expect(text).not.toMatch(/5-minute/i);
  });

  it('a failing /api/status shows the error and Retry, with no healthy-looking counters', async () => {
    installFakeBackend({ 'GET /api/status': () => [500, { success: false, error: 'Internal server error' }] });
    await act(() => useVaultStore.getState().initBackendConnection());
    render(<Timeline />);

    expect(screen.getByRole('alert').textContent).toContain('Internal server error');
    expect(screen.getByRole('button', { name: /Retry/ })).toBeTruthy();
    expect(screen.queryByText('No sealed windows yet')).toBeNull();
    expect(screen.queryByText(/No integrity problems/)).toBeNull();
    expect(screen.getByText('Window status unavailable')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/Demo data/i);
  });
});
