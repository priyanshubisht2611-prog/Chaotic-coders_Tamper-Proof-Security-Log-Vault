// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { SimulationConfirmModal } from './SimulationConfirmModal';
import { useVaultStore } from '@/store/useVaultStore';
import { resetStoreForDemo } from '@/test/storeHelpers';

describe('SimulationConfirmModal', () => {
  beforeEach(async () => {
    resetStoreForDemo();
    useVaultStore.getState().setVillainPlayed(true);
    await useVaultStore.getState().fetchWindows();
  });
  afterEach(() => cleanup());

  it('names the selected window it will attack, then attacks exactly that one', async () => {
    useVaultStore.getState().setSelectedId(4);
    useVaultStore.getState().setPendingSimulationAction('tamper');
    render(<SimulationConfirmModal />);

    expect(screen.getByRole('dialog').textContent).toContain('window #04 (your selection)');
    expect(document.activeElement?.textContent).toBe('Cancel');

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Change Log Line' }));
    });
    expect(useVaultStore.getState().windows.find((w) => w.id === 4)?.status).toBe('tampered');
  });

  it('says the server chooses when nothing is selected', () => {
    useVaultStore.getState().setPendingSimulationAction('tamper');
    render(<SimulationConfirmModal />);
    expect(screen.getByRole('dialog').textContent).toContain('the newest intact window (chosen by the server)');
  });

  it('Escape cancels without changing anything', () => {
    useVaultStore.getState().setPendingSimulationAction('tamper');
    render(<SimulationConfirmModal />);
    act(() => {
      fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    });
    expect(useVaultStore.getState().pendingSimulationAction).toBeNull();
    expect(useVaultStore.getState().windows.some((w) => w.status === 'tampered')).toBe(false);
  });
});
