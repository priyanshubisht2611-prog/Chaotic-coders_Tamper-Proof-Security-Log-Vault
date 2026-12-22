// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiLogRepository, mapStatus, snapshotFromApi, windowFromApi, windowStartBefore } from './apiLogRepository';
import { ApiWindowStatus } from './apiClient';
import { LogRepository } from './logRepository';
import { apiWindow, installFakeBackend, statusBody } from '@/test/fakeBackend';

describe('ApiLogRepository mapping (docs/API.md /api/status)', () => {
  it('maps all four backend statuses, including PENDING_ANCHOR', () => {
    expect(mapStatus('INTACT')).toBe('intact');
    expect(mapStatus('TAMPERED')).toBe('tampered');
    expect(mapStatus('MISSING')).toBe('missing');
    expect(mapStatus('PENDING_ANCHOR')).toBe('pending_anchor');
  });

  it('refuses unknown statuses instead of showing them as intact', () => {
    expect(() => mapStatus('NOT_ON_CHAIN' as ApiWindowStatus)).toThrow(/Unknown window status/);
  });

  it('keeps the real times, all three hashes, reason and batch', () => {
    const w = windowFromApi(
      apiWindow(3, {
        status: 'TAMPERED',
        reason: 'Recomputed hash differs from the on-chain anchor',
        timestamp: '2026-12-22T10:00:00Z',
        window_start: '2026-12-22T09:00:00Z',
        window_end: '2026-12-22T10:00:00Z',
        sealed_hash: 'aa',
        recomputed_hash: 'bb',
        anchored_hash: 'aa',
        batch_id: 4,
      }),
      3600,
    );
    expect(w).toMatchObject({
      id: 3,
      start: '2026-12-22T09:00:00Z',
      end: '2026-12-22T10:00:00Z',
      status: 'tampered',
      reason: 'Recomputed hash differs from the on-chain anchor',
      sealedHash: 'aa',
      recomputedHash: 'bb',
      anchoredHash: 'aa',
      anchored: true,
      batchId: 4,
    });
  });

  it('keeps null hashes for a MISSING window', () => {
    const w = windowFromApi(
      apiWindow(1, {
        status: 'MISSING',
        sealed_hash: null,
        recomputed_hash: null,
        timestamp: null,
        window_start: null,
        window_end: null,
      }),
      3600,
    );
    expect(w.sealedHash).toBeNull();
    expect(w.recomputedHash).toBeNull();
    expect(w.start).toBeNull();
    expect(w.end).toBeNull();
  });

  it('treats timestamp as the seal time, i.e. the END of the window', () => {
    // Regression: a window sealed at 10:00 was shown as 10:00-11:00.
    const first = windowFromApi(
      apiWindow(0, { timestamp: '2026-12-22T10:00:00Z', window_start: null, window_end: '2026-12-22T10:00:00Z' }),
      3600,
    );
    expect(first.end).toBe('2026-12-22T10:00:00Z');
    expect(first.start).toBe('2026-12-22T09:00:00.000Z');
    const older = windowFromApi(
      apiWindow(0, { timestamp: '2026-12-22T10:00:30Z', window_start: undefined, window_end: undefined }),
      30,
    );
    expect(older.end).toBe('2026-12-22T10:00:30Z');
    expect(older.start).toBe('2026-12-22T10:00:00.000Z');
  });

  it('derives a missing window start from window_seconds (e.g. 30 s demo windows)', () => {
    expect(windowStartBefore('2026-12-22T09:00:30Z', 30)).toBe('2026-12-22T09:00:00.000Z');
    expect(windowStartBefore('2026-12-22T09:00:00Z', null)).toBeNull();
    expect(windowStartBefore('not a date', 30)).toBeNull();
  });

  it('reports chain state and window length honestly', () => {
    const s = snapshotFromApi(
      statusBody([apiWindow(0, { status: 'PENDING_ANCHOR', anchored: false, anchored_hash: null, batch_id: null })], {
        window_seconds: 30,
        chain: { connected: false, chain_id: null, address: null, reason: 'RPC not reachable' },
      }),
    );
    expect(s.windowSeconds).toBe(30);
    expect(s.chain).toEqual({ connected: false, chainId: null, address: null, reason: 'RPC not reachable' });
    expect(s.windows[0].status).toBe('pending_anchor');
    expect(s.emptyReason).toBeNull();
  });

  it('explains an empty window list, preferring the backend warning', () => {
    expect(snapshotFromApi(statusBody([], { warning: 'No windows have been hashed yet' })).emptyReason).toBe(
      'No windows have been hashed yet',
    );
    expect(snapshotFromApi(statusBody([])).emptyReason).toMatch(/not sealed any log windows/);
  });
});

describe('ApiLogRepository calls', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('simulateAttack returns the window the backend actually tampered', async () => {
    installFakeBackend({ 'POST /api/simulate-attack': () => [200, { success: true, window_id: 2, line_index: 5 }] });
    await expect(new ApiLogRepository().simulateAttack()).resolves.toEqual({ windowId: 2, lineIndex: 5 });
  });

  it('resetDemo files a reset_demo dual-custody request instead of resetting', async () => {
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
    const backend = installFakeBackend({ 'POST /api/actions/request': () => [200, { success: true, approval }] });
    const result = await new ApiLogRepository().resetDemo();
    expect(result).toEqual({ kind: 'approval_requested', approval });
    expect((backend.calls[0].body as { action: string }).action).toBe('reset_demo');
  });

  it('has no deletion method: the live vault never deletes from the browser', () => {
    const repo: LogRepository = new ApiLogRepository();
    expect(repo.simulateDeletion).toBeUndefined();
  });

  it('getThreats returns scores and alerts from /api/user-scores', async () => {
    installFakeBackend({
      'GET /api/user-scores': () => [
        200,
        {
          success: true,
          scores: [{ user: 'zed', score: 40, level: 'MEDIUM', reasons: ['3 AUTH_FAILURE'] }],
          alerts: [
            {
              type: 'PASSWORD_SPRAY',
              source_ip: '203.0.113.7',
              user: null,
              count: 12,
              window_start: 'a',
              window_end: 'b',
              detail: 'd',
            },
          ],
        },
      ],
    });
    const t = await new ApiLogRepository().getThreats();
    expect(t.scores.map((s) => s.user)).toEqual(['zed']);
    expect(t.alerts[0].type).toBe('PASSWORD_SPRAY');
  });
});
