// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { SignInDialog } from './SignInDialog';
import { useVaultStore } from '@/store/useVaultStore';
import { getStoredApiKey } from '@/services/session';
import { installFakeBackend, sessionRoute, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';

const Harness: React.FC = () => (
  <>
    <button type="button" onClick={() => useVaultStore.getState().setSignInOpen(true)}>
      open sign-in
    </button>
    <SignInDialog />
  </>
);

describe('SignInDialog', () => {
  beforeEach(() => {
    resetStoreForLive();
    installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/user-scores': () => [200, { success: true, scores: [], alerts: [] }],
      'GET /api/actions/pending': () => [200, { success: true, pending: [] }],
    });
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const openDialog = () => {
    const opener = screen.getByRole('button', { name: 'open sign-in' });
    opener.focus();
    fireEvent.click(opener);
    return opener;
  };

  it('focuses the key field, validates the key, stores it and closes', async () => {
    render(<Harness />);
    openDialog();
    const input = screen.getByLabelText('API key');
    expect(document.activeElement).toBe(input);
    expect(input).toHaveProperty('type', 'password');

    fireEvent.change(input, { target: { value: TEST_KEYS.operator } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(useVaultStore.getState().session).toEqual({ principal: 'bob', role: 'operator' });
    expect(getStoredApiKey()).toBe(TEST_KEYS.operator);
  });

  it('shows an error for a rejected key and keeps the dialog open', async () => {
    render(<Harness />);
    openDialog();
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'not-a-real-key' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));

    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'That API key was not accepted.');
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(getStoredApiKey()).toBeNull();
  });

  it('closes on Escape and gives focus back to the opener', () => {
    render(<Harness />);
    const opener = openDialog();
    expect(screen.getByRole('dialog')).toBeTruthy();
    act(() => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it('keeps Tab inside the dialog', () => {
    render(<Harness />);
    openDialog();
    const dialog = screen.getByRole('dialog');
    const focusables = Array.from(dialog.querySelectorAll<HTMLElement>('button:not([disabled]), input'));
    const last = focusables[focusables.length - 1];
    last.focus();
    fireEvent.keyDown(last, { key: 'Tab' });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).toBe(focusables[0]);
  });
});
