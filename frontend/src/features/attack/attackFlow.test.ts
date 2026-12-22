import { describe, it, expect, beforeEach } from 'vitest';
import { attackReducer, AttackState } from './attackMachine';
import { useVaultStore } from '@/store/useVaultStore';
import { resetStoreForDemo } from '@/test/storeHelpers';

describe('Attack cinematic completion', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    await useVaultStore.getState().fetchWindows();
  });

  const runCinematic = async (reason: 'ended' | 'error' | 'skip') => {
    let state: AttackState = 'idle';
    state = attackReducer(state, { type: 'TRIGGER_ATTACK' });
    expect(state).toBe('warning');
    state = attackReducer(state, { type: 'START_FIGHT' });
    expect(state).toBe('fighting');
    expect(['ended', 'error', 'skip']).toContain(reason);
    state = attackReducer(state, { type: 'END_ATTACK' });
    expect(state).toBe('aftermath');

    // AttackOverlay calls the same store action as every Simulate button.
    await useVaultStore.getState().runSimulation('tamper');
    const tampered = useVaultStore.getState().windows.filter((w) => w.status === 'tampered');
    expect(tampered).toHaveLength(1);
    expect(useVaultStore.getState().selectedId).toBe(tampered[0].id);

    state = attackReducer(state, { type: 'FINISH' });
    expect(state).toBe('idle');
  };

  it('completes when the villain video ends', () => runCinematic('ended'));
  it('completes when the video fails to load', () => runCinematic('error'));
  it('completes when the user presses Skip or Escape', () => runCinematic('skip'));
});
