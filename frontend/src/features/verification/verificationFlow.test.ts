import { describe, it, expect, beforeEach } from 'vitest';
import { useVaultStore } from '@/store/useVaultStore';
import { resetStoreForDemo } from '@/test/storeHelpers';

describe('Verification flow with demo data (A -> V -> D -> V -> R)', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    useVaultStore.getState().setVillainPlayed(true);
    await useVaultStore.getState().fetchWindows();
  });

  it('runs the full flow with no stuck states', async () => {
    const store = useVaultStore.getState;

    await store().triggerModification('tamper'); // newest intact = window 9
    expect(store().windows.find((w) => w.id === 9)?.status).toBe('tampered');

    await store().startVerification();
    expect(store().isScanning).toBe(false);
    expect(store().toastMessage).toBe('Scan complete: 1 tampered, 0 missing, 9 intact, 2 pending anchor');

    store().setSelectedId(null);
    await store().triggerModification('delete'); // newest intact anchored = window 8
    expect(store().windows.find((w) => w.id === 8)?.status).toBe('missing');

    await store().startVerification();
    expect(store().toastMessage).toBe('Scan complete: 1 tampered, 1 missing, 8 intact, 2 pending anchor');

    await store().resetDemo();
    expect(store().windows.filter((w) => w.status === 'intact')).toHaveLength(10);
    expect(store().selectedId).toBeNull();
    expect(store().isModifying).toBe(false);
  });

  it('the sweep visits every window id, not a fixed 12', async () => {
    const visited: (number | null)[] = [];
    const unsub = useVaultStore.subscribe((s) => {
      if (s.isScanning && visited[visited.length - 1] !== s.scanningIndex) visited.push(s.scanningIndex);
    });
    await useVaultStore.getState().startVerification();
    unsub();
    expect(visited).toEqual([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]);
  });

  it('creates typed events, newest first, with a time', () => {
    useVaultStore.getState().addEvent('Test alert message', 'warning');
    const latest = useVaultStore.getState().events[0];
    expect(latest.message).toBe('Test alert message');
    expect(latest.type).toBe('warning');
    expect(latest.timestamp).toMatch(/^\d{2}:\d{2}:\d{2}$/);
  });
});
