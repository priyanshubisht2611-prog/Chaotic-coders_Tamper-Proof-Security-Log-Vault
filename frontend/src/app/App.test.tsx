// @vitest-environment jsdom
/** Smoke test: the whole dashboard renders on demo data without crashing. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { App } from './App';
import { useVaultStore } from '@/store/useVaultStore';
import { resetStoreForDemo } from '@/test/storeHelpers';

vi.mock('@/services/firebase', () => ({
  isFirebaseConfigured: () => false,
  requestNotificationPermission: vi.fn(),
  onForegroundMessage: () => () => {},
  getNotificationPermission: () => 'default',
}));

describe('App', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await act(() => useVaultStore.getState().fetchWindows());
  });
  afterEach(() => cleanup());

  it('renders demo data, labelled as such, with one card per window', () => {
    render(<App />);
    expect(screen.getAllByText(/Demo data/).length).toBeGreaterThan(0);
    expect(document.querySelectorAll('[id^="window-card-"]')).toHaveLength(12);
    // Live-only controls are hidden with demo data; the demo-only deletion is offered.
    expect(screen.queryByRole('button', { name: /Sign in/ })).toBeNull();
    expect(screen.getAllByRole('button', { name: /Simulate Deletion/ }).length).toBeGreaterThan(0);
    expect(document.body.textContent).not.toMatch(/independent hash/i);
  });
});
