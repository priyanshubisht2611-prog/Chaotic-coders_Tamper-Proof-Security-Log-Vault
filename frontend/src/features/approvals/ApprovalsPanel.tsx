import React, { useState } from 'react';
import { CheckCircle2, ClipboardCheck, Loader2, RefreshCw, XCircle } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { hasRole } from '@/services/session';
import { Approval } from '@/services/apiClient';
import { CollapsiblePanel } from '@/shared/ui/CollapsiblePanel';
import { formatUtc } from '@/features/timeline/statusStyles';

const ACTION_LABEL: Record<Approval['action'], string> = {
  reset_demo: 'Reset demo data (archive, then start fresh)',
  purge_archive: 'Purge archive',
  rotate_keys: 'Rotate API keys',
};

/**
 * Dual custody (docs/API.md /api/actions/*): one person requests a sensitive
 * action, a DIFFERENT admin approves or rejects it. The backend enforces the
 * rules; the UI only hides buttons that would certainly be refused.
 */
const ApprovalRow: React.FC<{ approval: Approval }> = ({ approval }) => {
  const session = useVaultStore((s) => s.session);
  const approve = useVaultStore((s) => s.approve);
  const reject = useVaultStore((s) => s.reject);
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState('');

  const isAdmin = hasRole(session, 'admin');
  const isOwnRequest = session?.principal === approval.requested_by;
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="p-3 rounded-xl bg-black/30 border border-white/5 space-y-2">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="font-heading font-bold text-white text-xs uppercase tracking-wide">
            {ACTION_LABEL[approval.action] ?? approval.action}
          </p>
          <p className="font-mono text-[10px] text-white/50">id {approval.approval_id}</p>
        </div>
        <span className="font-mono text-[10px] px-1.5 py-0.5 rounded border border-amber-500/30 bg-amber-500/10 text-amber-300">
          {approval.status}
        </span>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 font-mono text-[10px] text-white/70">
        <dt className="text-white/40">Requested by</dt>
        <dd>{approval.requested_by}</dd>
        <dt className="text-white/40">Requested</dt>
        <dd>{formatUtc(approval.requested_at)}</dd>
        <dt className="text-white/40">Expires</dt>
        <dd>{formatUtc(approval.expires_at)}</dd>
      </dl>

      {isAdmin && isOwnRequest && (
        <p className="text-[10px] text-white/50">You requested this; a different admin must decide.</p>
      )}
      {isAdmin && !isOwnRequest && !rejecting && (
        <div className="flex gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => run(() => approve(approval.approval_id))}
            className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-emerald-600/80 hover:bg-emerald-500 text-white text-[10px] font-heading font-bold uppercase tracking-wider disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
          >
            {busy ? <Loader2 className="w-3 h-3 animate-spin" /> : <CheckCircle2 className="w-3 h-3" />}
            <span>Approve &amp; run</span>
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => setRejecting(true)}
            className="inline-flex items-center space-x-1 px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 border border-white/10 text-white/80 text-[10px] font-heading font-bold uppercase tracking-wider disabled:opacity-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
          >
            <XCircle className="w-3 h-3" />
            <span>Reject</span>
          </button>
        </div>
      )}
      {rejecting && (
        <form
          className="space-y-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => reject(approval.approval_id, reason.trim() || 'Rejected from dashboard'));
          }}
        >
          <label htmlFor={`reject-${approval.approval_id}`} className="block text-[10px] font-mono text-white/60">
            Reason for rejecting
          </label>
          <input
            id={`reject-${approval.approval_id}`}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className="w-full px-2 py-1 rounded bg-black/40 border border-white/15 font-mono text-[11px] text-white focus:outline-none focus:border-[#2f6bff]"
          />
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={busy}
              className="px-2.5 py-1 rounded-lg bg-[#e11d2e]/80 hover:bg-[#e11d2e] text-white text-[10px] font-heading font-bold uppercase disabled:opacity-50"
            >
              Confirm reject
            </button>
            <button
              type="button"
              onClick={() => setRejecting(false)}
              className="px-2.5 py-1 rounded-lg bg-white/5 border border-white/10 text-white/70 text-[10px] font-heading font-bold uppercase"
            >
              Cancel
            </button>
          </div>
        </form>
      )}
    </li>
  );
};

export const ApprovalsPanel: React.FC = () => {
  const dataMode = useVaultStore((s) => s.dataMode);
  const session = useVaultStore((s) => s.session);
  const approvals = useVaultStore((s) => s.approvals);
  const approvalsError = useVaultStore((s) => s.approvalsError);
  const approvalsLoading = useVaultStore((s) => s.approvalsLoading);
  const fetchApprovals = useVaultStore((s) => s.fetchApprovals);
  const setSignInOpen = useVaultStore((s) => s.setSignInOpen);

  const pending = approvals.filter((a) => a.status === 'PENDING');

  return (
    <CollapsiblePanel
      eyebrow="Dual custody"
      title="Approvals"
      icon={<ClipboardCheck className="w-4 h-4" />}
      onOpen={() => void fetchApprovals()}
      badge={
        pending.length > 0 ? (
          <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-300">
            {pending.length} pending
          </span>
        ) : undefined
      }
    >
      {dataMode === 'demo' ? (
        <p className="text-white/50">
          Approvals exist only on a live backend. With demo data, Reset Demo restores the sample data at once.
        </p>
      ) : !session ? (
        <p className="text-white/50">
          <button type="button" onClick={() => setSignInOpen(true)} className="underline text-white/80">
            Sign in
          </button>{' '}
          to see pending requests.
        </p>
      ) : (
        <>
          <div className="flex items-center justify-between">
            <p className="text-white/50">
              {hasRole(session, 'admin')
                ? 'Approve or reject requests made by someone else.'
                : 'Only admins can decide. Your requests appear here until a second admin does.'}
            </p>
            <button
              type="button"
              onClick={() => void fetchApprovals()}
              aria-label="Refresh approvals"
              className="p-1 rounded text-white/50 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
            >
              {approvalsLoading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            </button>
          </div>
          {approvalsError && (
            <p role="alert" className="text-[#ff4d5a] font-mono">
              {approvalsError}
            </p>
          )}
          {pending.length === 0 && !approvalsError ? (
            <p className="text-white/40 font-mono">No pending requests.</p>
          ) : (
            <ul className="space-y-2" aria-label="Pending approvals">
              {pending.map((a) => (
                <ApprovalRow key={a.approval_id} approval={a} />
              ))}
            </ul>
          )}
        </>
      )}
    </CollapsiblePanel>
  );
};
