import React from 'react';
import { AlertTriangle, Inbox, RefreshCw } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { SummaryCounters } from './SummaryCounters';
import { TimeAxis } from './TimeAxis';
import { WindowGrid } from './WindowGrid';
import { TimelineSkeleton } from './TimelineSkeleton';
import { WindowDetailsPanel } from './WindowDetailsPanel';
import { formatWindowLength } from './statusStyles';
import { ControlBar } from '@/features/verification/ControlBar';
import { ScanBeam } from '@/features/verification/ScanBeam';
import { EventFeed } from '@/features/verification/EventFeed';
import { ThreatScoringAlert } from '@/features/verification/ThreatScoringAlert';
import { NotificationPanel } from '@/features/notifications/NotificationPanel';
import { ApprovalsPanel } from '@/features/approvals/ApprovalsPanel';
import { AuditTrailPanel } from '@/features/audit/AuditTrailPanel';

/** Shown when the backend answered but has not sealed any window yet. */
export const EmptyWindowsState: React.FC<{ reason: string | null; onRetry: () => void }> = ({
  reason,
  onRetry,
}) => (
  <div
    role="status"
    className="p-8 rounded-2xl border border-white/10 bg-[#0d1527]/50 text-center flex flex-col items-center space-y-3"
  >
    <div className="w-12 h-12 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center">
      <Inbox className="w-6 h-6 text-white/40" aria-hidden="true" />
    </div>
    <h3 className="font-heading uppercase tracking-wider text-white text-sm">No sealed windows yet</h3>
    <p className="text-xs font-mono text-vault-muted max-w-md">{reason ?? 'The backend returned no windows.'}</p>
    <button
      type="button"
      onClick={onRetry}
      className="px-3 py-1.5 rounded-lg bg-[#2f6bff]/20 hover:bg-[#2f6bff]/30 text-[#9db8ff] text-xs font-mono font-semibold border border-[#2f6bff]/40 focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
    >
      Check again
    </button>
  </div>
);

export const Timeline: React.FC = () => {
  const windows = useVaultStore((s) => s.windows);
  const loading = useVaultStore((s) => s.loading);
  const hasLoaded = useVaultStore((s) => s.hasLoaded);
  const error = useVaultStore((s) => s.error);
  const emptyReason = useVaultStore((s) => s.emptyReason);
  const windowSeconds = useVaultStore((s) => s.windowSeconds);
  const dataMode = useVaultStore((s) => s.dataMode);
  const fetchWindows = useVaultStore((s) => s.fetchWindows);
  // Data is loaded once by initBackendConnection (main.tsx) and then only on
  // explicit actions; there is deliberately no "fetch when empty" effect here.

  const showSkeleton = !hasLoaded || (loading && windows.length === 0);

  return (
    <section
      id="timeline"
      className="relative w-full max-w-[1600px] mx-auto px-6 lg:px-8 py-12"
      style={{
        backgroundImage: 'radial-gradient(rgba(47, 107, 255, 0.07) 1px, transparent 1px)',
        backgroundSize: '28px 28px',
      }}
    >
      <ControlBar />

      <div className="grid grid-cols-12 gap-8 items-start">
        <div className="col-span-8 space-y-6">
          <div className="flex flex-col space-y-2">
            <div className="flex items-center space-x-2">
              <span
                className={`h-2 w-2 rounded-full motion-safe:animate-ping ${
                  dataMode === 'live' ? 'bg-emerald-400' : 'bg-amber-400'
                }`}
              />
              <span
                className={`text-xs font-mono uppercase tracking-widest font-bold ${
                  dataMode === 'live' ? 'text-emerald-400' : 'text-amber-300'
                }`}
              >
                {dataMode === 'live' ? 'Live backend' : 'Demo data (backend unreachable)'}
              </span>
            </div>
            <h2 className="font-heading font-black text-2xl xl:text-3xl uppercase tracking-wider text-white">
              Sealed Log Windows
            </h2>
            <p className="text-sm text-vault-muted font-sans max-w-2xl">
              Logs are cut into windows of {formatWindowLength(windowSeconds)}. Each window is sealed with
              a SHA-256 hash that also covers the previous window&apos;s hash, so the windows form a chain;
              sealed hashes are then anchored on-chain in Merkle batches. Verification recomputes every
              hash from the logs and compares it with the anchor (or the local seal until it is anchored).
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="p-5 rounded-xl border border-[#e11d2e]/40 bg-[#e11d2e]/10 backdrop-blur-md flex items-center justify-between space-x-4"
            >
              <div className="flex items-center space-x-3 text-[#e11d2e]">
                <AlertTriangle className="h-6 w-6 flex-shrink-0" aria-hidden="true" />
                <div>
                  <h4 className="font-heading text-sm font-bold uppercase">Could not load window status</h4>
                  <p className="text-xs text-white/80 font-mono mt-0.5">{error}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => void fetchWindows()}
                className="px-4 py-2 rounded-lg bg-[#e11d2e] hover:bg-[#ff2a3c] text-white text-xs font-heading font-bold uppercase tracking-wider transition-all flex items-center space-x-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
              >
                <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Retry</span>
              </button>
            </div>
          )}

          {showSkeleton ? (
            <TimelineSkeleton />
          ) : (
            <>
              <ThreatScoringAlert />
              {windows.length === 0 ? (
                // With an error the alert above says what failed; zero counters would look healthy.
                error ? null : <EmptyWindowsState reason={emptyReason} onRetry={() => void fetchWindows()} />
              ) : (
                <>
                  <SummaryCounters />
                  <div className="relative space-y-6">
                    <ScanBeam />
                    <TimeAxis />
                    <WindowGrid />
                  </div>
                </>
              )}
            </>
          )}
        </div>

        <div className="col-span-4 sticky top-[72px] self-start space-y-5">
          <WindowDetailsPanel />
          <ApprovalsPanel />
          <AuditTrailPanel />
          <EventFeed />
          <NotificationPanel />
        </div>
      </div>
    </section>
  );
};
