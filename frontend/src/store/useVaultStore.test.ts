import { describe, it, expect, beforeEach } from 'vitest';
import {
  useVaultStore,
  selectSimulationTarget,
  selectDeletionTarget,
} from './useVaultStore';
import { resetStoreForDemo } from '@/test/storeHelpers';

/** Store behaviour with demo data (no backend). */
describe('useVaultStore with demo data', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await useVaultStore.getState().fetchWindows();
  });

  it('loads the demo windows and labels the data mode', () => {
    const s = useVaultStore.getState();
    expect(s.dataMode).toBe('demo');
    expect(s.windows).toHaveLength(12);
    expect(s.hasLoaded).toBe(true);
  });

  it('the first simulation plays the cinematic; the attack runs when it ends', async () => {
    useVaultStore.getState().setVillainPlayed(false);
    await useVaultStore.getState().triggerModification('tamper');
    expect(useVaultStore.getState().isAttackOverlayOpen).toBe(true);
    expect(useVaultStore.getState().villainPlayed).toBe(true);
    // Nothing changed yet: the overlay calls runSimulation when the video ends.
    expect(useVaultStore.getState().windows.every((w) => w.status !== 'tampered')).toBe(true);

    await useVaultStore.getState().runSimulation('tamper');
    expect(useVaultStore.getState().windows.find((w) => w.id === 9)?.status).toBe('tampered');
  });

  it('later simulations skip the cinematic and target the selected window', async () => {
    useVaultStore.getState().setVillainPlayed(true);
    useVaultStore.getState().setSelectedId(3);
    await useVaultStore.getState().triggerModification('tamper');
    const s = useVaultStore.getState();
    expect(s.isAttackOverlayOpen).toBe(false);
    expect(s.selectedId).toBe(3);
    expect(s.windows.find((w) => w.id === 3)?.status).toBe('tampered');
    expect(s.windows.find((w) => w.id === 3)?.detectedAt).toBeDefined();
    expect(s.toastMessage).toContain('Window 3 tampered');
    expect(s.isModifying).toBe(false);
  });

  it('demo deletion marks an anchored window missing', async () => {
    useVaultStore.getState().setVillainPlayed(true);
    useVaultStore.getState().setSelectedId(4);
    await useVaultStore.getState().triggerModification('delete');
    expect(useVaultStore.getState().windows.find((w) => w.id === 4)?.status).toBe('missing');
  });

  it('resetDemo restores demo data immediately and keeps villainPlayed', async () => {
    useVaultStore.getState().setVillainPlayed(true);
    await useVaultStore.getState().runSimulation('tamper');
    await useVaultStore.getState().resetDemo();
    const s = useVaultStore.getState();
    expect(s.windows.some((w) => w.status === 'tampered')).toBe(false);
    expect(s.villainPlayed).toBe(true);
    expect(s.selectedId).toBeNull();
    expect(s.events[0].message).toContain('Demo data reset');
  });

  it('fullReset clears villainPlayed and restores demo data', async () => {
    useVaultStore.getState().setVillainPlayed(true);
    await useVaultStore.getState().runSimulation('tamper');
    await useVaultStore.getState().fullReset();
    expect(useVaultStore.getState().villainPlayed).toBe(false);
    expect(useVaultStore.getState().windows.some((w) => w.status === 'tampered')).toBe(false);
  });

  it('threat detections in demo mode come from the demo repository', async () => {
    await useVaultStore.getState().fetchThreats();
    const t = useVaultStore.getState().threats;
    expect(t?.scores[0].user).toBe('mallory');
    expect(t?.alerts[0].type).toBe('BRUTE_FORCE');
  });

  it('preferences can be switched and default to sound off', () => {
    expect(useVaultStore.getState().soundEnabled).toBe(false);
    useVaultStore.getState().setShortcutsEnabled(false);
    expect(useVaultStore.getState().shortcutsEnabled).toBe(false);
  });
});

describe('simulation targeting selectors', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await useVaultStore.getState().fetchWindows();
  });

  it('attack: selected intact or pending window, otherwise let the server choose', () => {
    const s = useVaultStore.getState();
    expect(selectSimulationTarget({ windows: s.windows, selectedId: null })).toBeUndefined();
    expect(selectSimulationTarget({ windows: s.windows, selectedId: 5 })).toBe(5);
    expect(selectSimulationTarget({ windows: s.windows, selectedId: 11 })).toBe(11);
    const tampered = s.windows.map((w) => (w.id === 5 ? { ...w, status: 'tampered' as const } : w));
    expect(selectSimulationTarget({ windows: tampered, selectedId: 5 })).toBeUndefined();
  });

  it('deletion: selected anchored window, else the newest intact anchored window', () => {
    const s = useVaultStore.getState();
    expect(selectDeletionTarget({ windows: s.windows, selectedId: 2 })).toBe(2);
    expect(selectDeletionTarget({ windows: s.windows, selectedId: 11 })).toBe(9);
    expect(selectDeletionTarget({ windows: s.windows, selectedId: null })).toBe(9);
  });
});
