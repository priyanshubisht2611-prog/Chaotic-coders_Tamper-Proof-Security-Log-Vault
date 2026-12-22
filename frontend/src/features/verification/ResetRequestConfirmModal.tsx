import React, { useRef } from 'react';
import { RotateCcw, X } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { Button } from '@/shared/ui/Button';
import { Dialog } from '@/shared/ui/Dialog';

/**
 * Live mode only: confirms a reset_demo request before it is sent.
 *
 * Why a dialog: the request is recorded on the server (approval queue and
 * audit trail) and, once a second admin approves it, archives the whole data
 * folder. A single keypress (R) or click must not be enough for that.
 */
export const ResetRequestConfirmModal: React.FC = () => {
  const open = useVaultStore((s) => s.isResetConfirmOpen);
  const setOpen = useVaultStore((s) => s.setResetConfirmOpen);
  const resetDemo = useVaultStore((s) => s.resetDemo);
  const cancelRef = useRef<HTMLButtonElement>(null);

  const handleCancel = () => setOpen(false);
  const handleConfirm = async () => {
    setOpen(false);
    await resetDemo();
  };

  return (
    <Dialog
      open={open}
      onClose={handleCancel}
      labelledBy="reset-confirm-title"
      describedBy="reset-confirm-body"
      initialFocusRef={cancelRef}
    >
      <button
        type="button"
        onClick={handleCancel}
        className="absolute top-4 right-4 p-1 rounded-lg text-white/40 hover:text-white hover:bg-white/10 transition-colors"
        aria-label="Close dialog"
      >
        <X className="w-5 h-5" />
      </button>

      <div className="flex items-start space-x-3 mb-4">
        <div className="p-3 rounded-xl border flex-shrink-0 border-[#2f6bff]/40 bg-[#2f6bff]/10 text-[#7fa4ff]">
          <RotateCcw className="w-6 h-6" />
        </div>
        <div>
          <span className="text-[10px] font-mono uppercase tracking-wider text-amber-400 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20">
            Live backend · dual custody
          </span>
          <h3
            id="reset-confirm-title"
            className="font-heading font-black text-xl uppercase tracking-wider text-white mt-1"
          >
            Request a demo reset?
          </h3>
        </div>
      </div>

      <div id="reset-confirm-body" className="space-y-3 font-sans text-sm text-vault-muted leading-relaxed">
        <p>
          This files a <span className="font-mono text-white">reset_demo</span> request on the server. It
          is recorded in the audit trail and waits in the Approvals panel.
        </p>
        <p>
          If a <strong className="text-white">different admin</strong> approves it, the backend moves the
          whole data folder to <span className="font-mono text-white">data/archive/&lt;timestamp&gt;/</span>{' '}
          and starts fresh. Evidence is archived, never deleted.
        </p>
      </div>

      <div className="mt-6 flex items-center justify-end space-x-3">
        <Button
          ref={cancelRef}
          variant="secondary"
          onClick={handleCancel}
          className="py-2 px-4 text-xs font-mono uppercase tracking-wider"
        >
          Cancel
        </Button>
        <Button
          variant="primary"
          onClick={handleConfirm}
          className="py-2 px-5 text-xs font-mono uppercase tracking-wider font-bold"
        >
          Send Reset Request
        </Button>
      </div>
    </Dialog>
  );
};
