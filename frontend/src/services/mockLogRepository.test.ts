import { describe, expect, it } from 'vitest';
import { MockLogRepository, tamperedHashOf } from './mockLogRepository';
import { INITIAL_MOCK_LOGS } from '@/data/mockLogs';

const repo = () => new MockLogRepository(INITIAL_MOCK_LOGS, { delayMs: 0 });

describe('MockLogRepository (demo data)', () => {
  it('starts with anchored intact windows and two pending anchors, ids from 0', async () => {
    const s = await repo().getSnapshot();
    expect(s.windows.map((w) => w.id)).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
    expect(s.windows.filter((w) => w.status === 'pending_anchor').map((w) => w.id)).toEqual([10, 11]);
    expect(s.windowSeconds).toBe(3600);
  });

  it('uses no well-known placeholder hashes (empty string / "password")', () => {
    const hashes = INITIAL_MOCK_LOGS.map((w) => w.sealedHash);
    expect(hashes).not.toContain('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
    expect(hashes).not.toContain('5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8');
    expect(new Set(hashes).size).toBe(hashes.length);
  });

  it('attacks the newest intact window by default, like the backend', async () => {
    const r = repo();
    expect(await r.simulateAttack()).toEqual({ windowId: 9, lineIndex: 0 });
    const w = (await r.getSnapshot()).windows.find((x) => x.id === 9)!;
    expect(w.status).toBe('tampered');
    expect(w.recomputedHash).toBe(tamperedHashOf(w.sealedHash!));
    expect(w.anchoredHash).toBe(w.sealedHash);
  });

  it('attacks the requested window', async () => {
    const r = repo();
    expect((await r.simulateAttack(4)).windowId).toBe(4);
  });

  it('only shows anchored windows as missing', async () => {
    const r = repo();
    await r.simulateDeletion(2);
    const w = (await r.getSnapshot()).windows.find((x) => x.id === 2)!;
    expect(w.status).toBe('missing');
    expect(w.anchoredHash).not.toBeNull();
    await expect(r.simulateDeletion(11)).rejects.toThrow(/not anchored/);
  });

  it('reset restores the original demo data immediately', async () => {
    const r = repo();
    await r.simulateAttack(1);
    const result = await r.resetDemo();
    expect(result.kind).toBe('reset');
    expect((await r.getSnapshot()).windows).toEqual(INITIAL_MOCK_LOGS);
  });
});
