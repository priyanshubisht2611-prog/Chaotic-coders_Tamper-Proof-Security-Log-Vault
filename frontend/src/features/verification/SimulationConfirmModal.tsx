import React, { useRef, useState } from 'react';
import { Zap, Trash2, X, ShieldAlert } from 'lucide-react';
import { useVaultStore, selectSimulationTarget, selectDeletionTarget } from '@/store/useVaultStore';
import { Button } from '@/shared/ui/Button';
import { Dialog } from '@/shared/ui/Dialog';

/** Asks before any simulated attack, and says exactly which window it will hit. */
export const SimulationConfirmModal: React.FC = () => {
  const pendingAction = useVaultStore((s) => s.pendingSimulationAction);
  const setPendingAction = useVaultStore((s) => s.setPendingSimulationAction);
  const setSkipSimulationConfirm = useVaultStore((s) => s.setSkipSimulationConfirm);
  const triggerModification = useVaultStore((s) => s.triggerModification);
  const dataMode = useVaultStore((s) => s.dataMode);
  const tamperTarget = useVaultStore(selectSimulationTarget);
  const deleteTarget = useVaultStore(selectDeletionTarget);

  const [dontAskAgain, setDontAskAgain] = useState(false);
  const cancelRef = useRef<HTMLButtonElement>(null);

  const handleCancel = () => setPendingAction(null);

  const handleConfirm = async () => {
    if (dontAskAgain) setSkipSimulationConfirm(true);
    const action = pendingAction;
    setPendingAction(null);
    if (action) await triggerModification(action);
  };

  const isTamper = pendingAction !== 'delete';
  const targetText = isTamper
    ? tamperTarget !== undefined
      ? `window #${String(tamperTarget).padStart(2, '0')} (your selection)`
      : 'the newest intact window (chosen by the server)'
    : deleteTarget !== null
      ? `window #${String(deleteTarget).padStart(2, '0')}`
      : 'no window (none is anchored and intact)';

  return (
    <Dialog
      open={pendingAction !== null}
      onClose={handleCancel}
      labelledBy="confirm-modal-title"
      describedBy="confirm-modal-body"
      initialFocusRef={cancelRef}
    >
      <div
        className={`absolute -top-20 -right-20 w-44 h-44 rounded-full blur-3xl pointer-events-none opacity-20 ${
          isTamper ? 'bg-[#e11d2e]' : 'bg-amber-500'
        }`}
      />

      <button
        type="button"
        onClick={handleCancel}
        className="absolute top-4 right-4 p-1 rounded-lg text-white/40 hover:text-white hover:bg-white/10 transition-colors"
        aria-label="Close dialog"
      >
        <X className="w-5 h-5" />
      </button>

      <div className="flex items-start space-x-3 mb-4">
        <div
          className={`p-3 rounded-xl border flex-shrink-0 ${
            isTamper
              ? 'border-[#e11d2e]/40 bg-[#e11d2e]/10 text-[#ff4d5a]'
              : 'border-amber-500/40 bg-amber-500/10 text-amber-400'
          }`}
        >
          {isTamper ? <Zap className="w-6 h-6" /> : <Trash2 className="w-6 h-6" />}
        </div>
        <div>
          <div className="flex items-center space-x-2">
            <span className="text-[10px] font-mono uppercase tracking-wider text-vault-muted bg-white/5 px-2 py-0.5 rounded border border-white/5">
              Operational Safeguard
            </span>
            <span className="text-[10px] font-mono uppercase tracking-wider text-amber-400 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20">
              {dataMode === 'live' ? 'Live backend' : 'Demo data'}
            </span>
          </div>
          <h3
            id="confirm-modal-title"
            className="font-heading font-black text-xl uppercase tracking-wider text-white mt-1"
          >
            {isTamper ? 'Confirm Attack Simulation' : 'Confirm Deletion Simulation'}
          </h3>
        </div>
      </div>

      <div id="confirm-modal-body" className="space-y-3 font-sans text-sm text-vault-muted leading-relaxed">
        <p>
          {isTamper ? (
            <>
              This changes <strong className="text-white">one log line</strong> inside{' '}
              <span className="font-mono text-[#ff4d5a]">{targetText}</span>. Its recomputed SHA-256
              hash will no longer match the sealed and anchored hash, so it should show as tampered.
            </>
          ) : (
            <>
              This removes the local record of{' '}
              <span className="font-mono text-amber-300">{targetText}</span> from the demo data. Its
              on-chain anchor remains, so the window should show as missing.
            </>
          )}
        </p>

        <div className="p-3 rounded-xl bg-white/5 border border-white/5 text-xs font-mono space-y-1">
          <div className="flex items-center space-x-2 text-white/70">
            <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
            <span>
              {dataMode === 'live'
                ? 'Live: needs operator role and a backend started with SENTINEL_DEMO_MODE=1'
                : 'Demo data only: nothing leaves this browser'}
            </span>
          </div>
          <p className="text-[11px] text-white/50 pl-5">
            {dataMode === 'live'
              ? 'Undo with Reset Demo, which needs approval from a second admin. Evidence is archived, never deleted.'
              : 'Undo at any time with Reset Demo [R].'}
          </p>
        </div>
      </div>

      <div className="mt-5 pt-3 border-t border-white/10 flex items-center space-x-2">
        <input
          type="checkbox"
          id="dont-ask-again"
          checked={dontAskAgain}
          onChange={(e) => setDontAskAgain(e.target.checked)}
          className="w-4 h-4 rounded bg-white/10 border-white/20 text-[#2f6bff] focus:ring-[#2f6bff] focus:ring-offset-0 cursor-pointer"
        />
        <label htmlFor="dont-ask-again" className="text-xs text-white/70 font-sans cursor-pointer select-none">
          Do not prompt for confirmation again this session
        </label>
      </div>

      <div className="mt-5 flex items-center justify-end space-x-3">
        <Button
          ref={cancelRef}
          variant="secondary"
          onClick={handleCancel}
          className="py-2 px-4 text-xs font-mono uppercase tracking-wider"
        >
          Cancel
        </Button>
        <Button
          variant={isTamper ? 'danger' : 'primary'}
          onClick={handleConfirm}
          disabled={!isTamper && deleteTarget === null}
          className={`py-2 px-5 text-xs font-mono uppercase tracking-wider font-bold ${
            !isTamper ? 'bg-amber-600 hover:bg-amber-500 text-white border-amber-400/40' : ''
          }`}
        >
          {isTamper ? 'Change Log Line' : 'Remove Record'}
        </Button>
      </div>
    </Dialog>
  );
};
