import { describe, it, expect, beforeEach } from 'vitest';
import {
  useVaultStore,
  selectIntactCount,
  selectTamperedCount,
  selectMissingCount,
  selectPendingCount,
} from '@/store/useVaultStore';
import { formatTickTime } from './TimeAxis';
import { formatUtc, formatWindowLength, shortHash } from './statusStyles';
import { resetStoreForDemo } from '@/test/storeHelpers';

describe('Timeline logic', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await useVaultStore.getState().fetchWindows();
  });

  it('formats tick times in UTC and tolerates missing times', () => {
    expect(formatTickTime('2026-10-27T12:00:00Z')).toBe('12:00');
    expect(formatTickTime('2026-10-27T14:35:00Z')).toBe('14:35');
    expect(formatTickTime(null)).toBe('--:--');
  });

  it('formats window lengths from window_seconds', () => {
    expect(formatWindowLength(3600)).toBe('1 h');
    expect(formatWindowLength(300)).toBe('5 min');
    expect(formatWindowLength(30)).toBe('30 s');
    expect(formatWindowLength(null)).toBe('unknown length');
  });

  it('formats UTC timestamps and short hashes', () => {
    expect(formatUtc('2026-12-22T09:00:00Z')).toBe('2026-12-22 09:00:00 UTC');
    expect(formatUtc(null)).toBe('Not recorded');
    expect(shortHash('abcdef0123456789')).toBe('abcdef01…');
    expect(shortHash(null)).toBe('—');
  });

  it('counts each status, including pending anchors', () => {
    const s = useVaultStore.getState();
    expect(selectIntactCount(s)).toBe(10);
    expect(selectPendingCount(s)).toBe(2);
    expect(selectTamperedCount(s)).toBe(0);
    expect(selectMissingCount(s)).toBe(0);
  });

  it('updates counts after an attack on a chosen window', async () => {
    useVaultStore.getState().setSelectedId(7);
    await useVaultStore.getState().runSimulation('tamper');
    const s = useVaultStore.getState();
    expect(selectIntactCount(s)).toBe(9);
    expect(selectTamperedCount(s)).toBe(1);
  });

  it('tracks hovered and selected ids', () => {
    useVaultStore.getState().setHoveredId(5);
    useVaultStore.getState().setSelectedId(5);
    expect(useVaultStore.getState().hoveredId).toBe(5);
    expect(useVaultStore.getState().selectedId).toBe(5);
    useVaultStore.getState().setHoveredId(null);
    expect(useVaultStore.getState().hoveredId).toBeNull();
  });
});
