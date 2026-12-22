import { describe, it, expect, beforeEach } from 'vitest';
import { useVaultStore, selectFilteredWindows, generateAuditManifest } from './useVaultStore';
import { INITIAL_MOCK_LOGS } from '@/data/mockLogs';
import { resetStoreForDemo } from '@/test/storeHelpers';

describe('filtering, search and export', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await useVaultStore.getState().fetchWindows();
  });

  it('filters by every status, including pending_anchor', async () => {
    useVaultStore.getState().setSelectedId(7);
    await useVaultStore.getState().runSimulation('tamper');
    const s = () => useVaultStore.getState();

    s().setStatusFilter('tampered');
    expect(selectFilteredWindows(s()).map((w) => w.id)).toEqual([7]);
    s().setStatusFilter('pending_anchor');
    expect(selectFilteredWindows(s()).map((w) => w.id)).toEqual([10, 11]);
    s().setStatusFilter('all');
    expect(selectFilteredWindows(s())).toHaveLength(12);
  });

  it('searches by id, any hash and status label', () => {
    const s = () => useVaultStore.getState();
    s().setWindowSearchQuery('7');
    expect(selectFilteredWindows(s()).some((w) => w.id === 7)).toBe(true);

    const prefix = INITIAL_MOCK_LOGS[3].sealedHash!.slice(0, 12);
    s().setWindowSearchQuery(prefix);
    expect(selectFilteredWindows(s()).map((w) => w.id)).toEqual([3]);

    s().setWindowSearchQuery('pending');
    expect(selectFilteredWindows(s()).map((w) => w.id)).toEqual([10, 11]);
  });

  it('exports an unsigned JSON snapshot with all three hashes and no invented checkpoint ids', async () => {
    useVaultStore.getState().setSelectedId(2);
    await useVaultStore.getState().runSimulation('tamper');
    const m = generateAuditManifest(useVaultStore.getState());

    expect(m.signed).toBe(false);
    expect(m.source).toBe('demo data');
    expect(m.windowSeconds).toBe(3600);
    expect(m.summary).toMatchObject({ total: 12, tampered: 1, intact: 9, pendingAnchor: 2 });
    expect(m.summary.verificationStatus).toBe('INTEGRITY_COMPROMISED');
    const w2 = m.windows.find((w) => w.windowId === 2)!;
    expect(w2.recomputedHash).not.toBe(w2.anchoredHash);
    expect(w2.merkleBatchId).toBe(0);
    expect(JSON.stringify(m)).not.toContain('VAULT-CKPT');
  });

  it('reports no problems when everything matches', () => {
    expect(generateAuditManifest(useVaultStore.getState()).summary.verificationStatus).toBe('NO_PROBLEMS_FOUND');
  });
});
