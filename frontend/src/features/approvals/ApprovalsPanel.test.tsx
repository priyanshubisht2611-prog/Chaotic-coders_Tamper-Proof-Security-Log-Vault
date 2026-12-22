// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ApprovalsPanel } from './ApprovalsPanel';
import { useVaultStore } from '@/store/useVaultStore';
import { storeApiKey } from '@/services/session';
import { installFakeBackend, sessionRoute, statusBody, TEST_KEYS } from '@/test/fakeBackend';
import { resetStoreForLive } from '@/test/storeHelpers';
import type { Approval } from '@/services/apiClient';

const approval = (id: string, requestedBy: string): Approval => ({
  approval_id: id,
  action: 'reset_demo',
  details: {},
  requested_by: requestedBy,
  requested_at: '2026-12-22T10:00:00Z',
  expires_at: '2026-12-22T11:00:00Z',
  status: 'PENDING',
  decided_by: null,
  decided_at: null,
});

describe('ApprovalsPanel', () => {
  let pending: Approval[];
  let backend: ReturnType<typeof installFakeBackend>;

  beforeEach(async () => {
    resetStoreForLive();
    pending = [approval('ap-bob', 'bob'), approval('ap-alice', 'alice')];
    storeApiKey(TEST_KEYS.admin); // alice, admin
    backend = installFakeBackend({
      'GET /api/session': sessionRoute,
      'GET /api/status': () => [200, statusBody([])],
      'GET /api/actions/pending': () => [200, { success: true, pending }],
      'POST /api/actions/approve': (c) => {
        const id = (c.body as { approval_id: string }).approval_id;
        pending = pending.filter((a) => a.approval_id !== id);
        return [200, { success: true, approval: { ...approval(id, 'bob'), status: 'APPROVED' }, result: {} }];
      },
    });
    await useVaultStore.getState().restoreSession();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('lists pending requests and lets an admin approve someone else’s, not their own', async () => {
    render(<ApprovalsPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Approvals/ }));

    const items = await screen.findAllByRole('listitem');
    expect(items).toHaveLength(2);
    const [bobs, own] = items;
    expect(bobs.textContent).toContain('bob');
    expect(own.textContent).toContain('a different admin must decide');
    expect(own.querySelector('button')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /Approve/ }));
    await waitFor(() => expect(screen.getAllByRole('listitem')).toHaveLength(1));
    expect(backend.callsTo('POST', '/api/actions/approve')[0].body).toEqual({ approval_id: 'ap-bob' });
  });

  it('asks to sign in when nobody is signed in', () => {
    useVaultStore.getState().signOut();
    render(<ApprovalsPanel />);
    fireEvent.click(screen.getByRole('button', { name: /Approvals/ }));
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeTruthy();
  });
});
