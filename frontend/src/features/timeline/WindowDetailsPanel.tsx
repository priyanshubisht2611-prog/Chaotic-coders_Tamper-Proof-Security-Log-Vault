import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Copy, Check, Clock, Fingerprint, Layers, Link2, AlertTriangle } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { LogWindow, referenceHash } from '@/types/log';
import { Toast, ToastType } from '@/shared/ui/Toast';
import { shouldIgnoreShortcut } from '@/shared/keyboard';
import { AiInvestigationPanel } from '@/features/investigation/AiInvestigationPanel';
import { StatusBadge, formatTickTime, formatUtc, formatWindowLength } from './statusStyles';

export const Kbd: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <kbd className="inline-flex items-center justify-center min-w-[20px] px-1.5 py-0.5 text-[10px] font-mono font-bold text-white/90 bg-white/10 border border-white/20 rounded shadow-sm">
    {children}
  </kbd>
);

const GENESIS = '0'.repeat(64);

const STATUS_BOX: Record<LogWindow['status'], string> = {
  intact: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300',
  tampered: 'border-[#e11d2e]/50 bg-[#e11d2e]/10 text-[#ff4d5a]',
  missing: 'border-neutral-600/50 bg-neutral-800/40 text-neutral-300',
  pending_anchor: 'border-sky-500/40 bg-sky-500/10 text-sky-200',
};

const STATUS_HEADLINE: Record<LogWindow['status'], string> = {
  intact: 'Recomputed hash matches its reference',
  tampered: 'Integrity failure: hash mismatch',
  missing: 'Record missing: anchored on-chain, gone locally',
  pending_anchor: 'Matches its local seal; waiting for an on-chain anchor',
};

interface HashRowProps {
  label: string;
  hint: string;
  value: string | null;
  mismatch: boolean;
  onCopy: (value: string, label: string) => void;
}

/** One labelled hash with a copy button; red when it disagrees with the reference. */
const HashRow: React.FC<HashRowProps> = ({ label, hint, value, mismatch, onCopy }) => (
  <div className="space-y-1">
    <div className="flex items-center justify-between text-xs">
      <div className="flex items-center space-x-1.5 font-mono">
        <Fingerprint className={`w-3.5 h-3.5 ${mismatch ? 'text-[#e11d2e]' : 'text-emerald-400'}`} aria-hidden="true" />
        <span className="text-white/70">{label}</span>
        <span className="text-white/35 text-[10px]">{hint}</span>
      </div>
      {value && (
        <button
          type="button"
          onClick={() => onCopy(value, label)}
          aria-label={`Copy ${label}`}
          className="inline-flex items-center space-x-1 px-2 py-0.5 rounded bg-white/5 hover:bg-white/10 text-white/80 text-[10px] font-mono border border-white/10 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          <Copy className="w-3 h-3 text-white/60" />
          <span>Copy</span>
        </button>
      )}
    </div>
    <div
      className={`p-2 bg-black/40 border rounded-xl font-mono text-[11px] break-all select-all leading-relaxed ${
        value === null
          ? 'border-neutral-700 text-neutral-500 italic'
          : mismatch
            ? 'border-[#e11d2e]/50 text-[#ff4d5a] bg-[#e11d2e]/5'
            : 'border-white/10 text-white/90'
      }`}
    >
      {value ?? 'none'}
    </div>
  </div>
);

export const WindowDetailsPanel: React.FC = () => {
  const windows = useVaultStore((s) => s.windows);
  const windowSeconds = useVaultStore((s) => s.windowSeconds);
  const selectedId = useVaultStore((s) => s.selectedId);
  const setSelectedId = useVaultStore((s) => s.setSelectedId);
  const fullReset = useVaultStore((s) => s.fullReset);
  const shortcutsEnabled = useVaultStore((s) => s.shortcutsEnabled);

  const [copied, setCopied] = useState(false);
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [toastType, setToastType] = useState<ToastType>('info');

  const sortedWindows = useMemo(() => [...windows].sort((a, b) => a.id - b.id), [windows]);
  const selectedWindow = useMemo(
    () => windows.find((w) => w.id === selectedId) || null,
    [windows, selectedId],
  );
  const previousWindow = useMemo(
    () => (selectedWindow ? windows.find((w) => w.id === selectedWindow.id - 1) ?? null : null),
    [windows, selectedWindow],
  );

  const handleCopyHash = useCallback(async (hash: string, label: string) => {
    try {
      await navigator.clipboard.writeText(hash);
      setCopied(true);
      setToastType('success');
      setToastMessage(`${label} copied to clipboard`);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setToastType('warning');
      setToastMessage('Clipboard not available: select the hash text and copy it manually');
    }
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (shouldIgnoreShortcut(e, shortcutsEnabled)) return;

      if (e.shiftKey && (e.key === 'R' || e.key === 'r')) {
        e.preventDefault();
        void fullReset();
        return;
      }
      if (e.key === 'Escape') {
        setSelectedId(null);
        return;
      }
      if (e.key === 'c' || e.key === 'C') {
        const hash = selectedWindow?.recomputedHash ?? selectedWindow?.sealedHash;
        if (selectedWindow && hash) {
          e.preventDefault();
          void handleCopyHash(hash, `Window #${selectedWindow.id} hash`);
        }
        return;
      }

      const isArrow = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key);
      if (!isArrow || sortedWindows.length === 0) return;
      e.preventDefault();

      const currentIndex = sortedWindows.findIndex((w) => w.id === selectedId);
      let nextIndex = 0;
      if (currentIndex === -1) {
        nextIndex = e.key === 'ArrowUp' || e.key === 'ArrowLeft' ? sortedWindows.length - 1 : 0;
      } else {
        // The grid has 3 columns.
        const deltas: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: 3, ArrowUp: -3 };
        const delta = deltas[e.key] ?? 0;
        nextIndex = Math.min(sortedWindows.length - 1, Math.max(0, currentIndex + delta));
      }
      const nextWindow = sortedWindows[nextIndex];
      if (nextWindow) {
        setSelectedId(nextWindow.id);
        document.getElementById(`window-card-${nextWindow.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [selectedId, selectedWindow, sortedWindows, setSelectedId, handleCopyHash, fullReset, shortcutsEnabled]);

  const ref = selectedWindow ? referenceHash(selectedWindow) : null;
  const previousHash =
    selectedWindow?.id === 0 ? GENESIS : previousWindow ? previousWindow.sealedHash ?? previousWindow.anchoredHash : null;

  return (
    <>
      <Toast message={toastMessage} onClose={() => setToastMessage(null)} type={toastType} duration={5000} />

      <aside
        aria-label="Window details"
        className="w-full rounded-2xl border border-white/10 bg-[#0d1527]/70 backdrop-blur-xl p-6 min-h-[480px] flex flex-col justify-between shadow-[0_12px_40px_rgba(0,0,0,0.4)] relative overflow-hidden"
      >
        <div className="absolute -top-24 -right-24 w-48 h-48 bg-[#2f6bff]/10 rounded-full blur-3xl pointer-events-none" />

        <div className="flex-1 flex flex-col">
          <AnimatePresence mode="wait">
            {!selectedWindow ? (
              <motion.div
                key="empty"
                initial={{ opacity: 0, x: 12 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -12 }}
                transition={{ duration: 0.18, ease: 'easeOut' }}
                className="flex-1 flex flex-col items-center justify-center text-center py-12"
              >
                <div className="w-16 h-16 rounded-2xl bg-white/5 border border-white/10 flex items-center justify-center text-vault-muted mb-4 shadow-inner">
                  <Layers className="w-8 h-8 text-white/30" />
                </div>
                <h3 className="font-heading font-bold text-lg uppercase tracking-wider text-white">Window Details</h3>
                <p className="mt-2 text-sm text-vault-muted font-sans max-w-[240px] leading-relaxed">
                  Select a window to inspect its sealed, recomputed and anchored hashes.
                </p>
              </motion.div>
            ) : (
              <motion.div
                key={`window-${selectedWindow.id}`}
                initial={{ opacity: 0, x: 12 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -12 }}
                transition={{ duration: 0.2, ease: 'easeOut' }}
                className="space-y-4 max-h-[640px] overflow-y-auto pr-1"
              >
                <div className="flex items-center justify-between border-b border-white/10 pb-3">
                  <div>
                    <span className="text-[10px] font-mono uppercase tracking-widest text-[#2f6bff] block">
                      Sealed log window
                    </span>
                    <h3 className="font-heading font-black text-xl uppercase tracking-wider text-white">
                      WINDOW #{selectedWindow.id.toString().padStart(2, '0')}
                    </h3>
                  </div>
                  <StatusBadge status={selectedWindow.status} size="md" />
                </div>

                <div className={`p-3 rounded-xl border flex items-start space-x-3 ${STATUS_BOX[selectedWindow.status]}`}>
                  <AlertTriangle className="w-5 h-5 flex-shrink-0 mt-0.5" aria-hidden="true" />
                  <div>
                    <p className="text-xs font-bold leading-snug">{STATUS_HEADLINE[selectedWindow.status]}</p>
                    <p className="text-[11px] text-white/75 font-sans mt-0.5 leading-relaxed">
                      {selectedWindow.reason ?? 'The backend gave no reason.'}
                    </p>
                  </div>
                </div>

                <dl className="p-3 rounded-xl bg-white/5 border border-white/5 space-y-2 text-xs font-mono">
                  <div className="flex items-center justify-between">
                    <dt className="flex items-center space-x-1.5 text-white/60">
                      <Clock className="w-3.5 h-3.5 text-white/50" aria-hidden="true" />
                      <span>Time range</span>
                    </dt>
                    <dd className="text-white font-semibold">
                      {formatTickTime(selectedWindow.start)} - {formatTickTime(selectedWindow.end)} UTC
                    </dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/60">Starts</dt>
                    <dd className="text-white/85">{formatUtc(selectedWindow.start, 'unknown')}</dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/60">Window length</dt>
                    <dd className="text-white/85">{formatWindowLength(windowSeconds)}</dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/60">Log lines</dt>
                    <dd className="text-white/85">{selectedWindow.numLines}</dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/60">Hash version</dt>
                    <dd className="text-white/85">{selectedWindow.hashVersion ?? 'unknown'}</dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-white/60">On-chain anchor</dt>
                    <dd className={selectedWindow.anchored ? 'text-emerald-300' : 'text-sky-300'}>
                      {selectedWindow.anchored ? `Merkle batch #${selectedWindow.batchId ?? '?'}` : 'not anchored yet'}
                    </dd>
                  </div>
                  <div className="pt-1 border-t border-white/5 flex items-center justify-between gap-2">
                    <dt className="flex items-center space-x-1.5 text-white/60">
                      <Link2 className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Chained to previous</span>
                    </dt>
                    <dd className="text-white/80 text-[10px] bg-black/40 px-1.5 py-0.5 rounded border border-white/5">
                      {previousHash === GENESIS
                        ? 'genesis (64 zeros)'
                        : previousHash
                          ? `${previousHash.slice(0, 16)}…`
                          : 'previous window not available'}
                    </dd>
                  </div>
                </dl>

                <div className="space-y-3">
                  <HashRow
                    label="Recomputed hash"
                    hint="(from the logs now)"
                    value={selectedWindow.recomputedHash}
                    mismatch={Boolean(ref && selectedWindow.recomputedHash && selectedWindow.recomputedHash !== ref)}
                    onCopy={handleCopyHash}
                  />
                  <HashRow
                    label="Sealed hash"
                    hint="(hash_chain.json)"
                    value={selectedWindow.sealedHash}
                    mismatch={Boolean(
                      selectedWindow.anchoredHash &&
                        selectedWindow.sealedHash &&
                        selectedWindow.sealedHash !== selectedWindow.anchoredHash,
                    )}
                    onCopy={handleCopyHash}
                  />
                  <HashRow
                    label="Anchored hash"
                    hint="(on-chain Merkle batch)"
                    value={selectedWindow.anchoredHash}
                    mismatch={false}
                    onCopy={handleCopyHash}
                  />
                  {copied && (
                    <p className="flex items-center space-x-1 text-[10px] font-mono text-emerald-400" aria-hidden="true">
                      <Check className="w-3 h-3" />
                      <span>Copied</span>
                    </p>
                  )}
                </div>

                {selectedWindow.detectedAt && (
                  <div className="p-2.5 rounded-lg bg-[#e11d2e]/10 border border-[#e11d2e]/30 flex flex-col space-y-1">
                    <span className="text-[10px] font-mono uppercase tracking-wider text-[#e11d2e]">
                      First seen by this dashboard
                    </span>
                    <span className="font-mono text-[#ff4d5a] font-semibold text-[11px]">
                      {formatUtc(selectedWindow.detectedAt)}
                    </span>
                  </div>
                )}

                <AiInvestigationPanel key={selectedWindow.id} windowId={selectedWindow.id} />
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {shortcutsEnabled && (
          <div className="mt-6 pt-4 border-t border-white/10 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center space-x-1.5">
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd>
              <Kbd>←</Kbd>
              <Kbd>→</Kbd>
              <span className="text-[11px] text-vault-muted font-sans ml-1">Navigate</span>
            </div>
            <div className="flex items-center space-x-1">
              <Kbd>C</Kbd>
              <span className="text-[11px] text-vault-muted font-sans ml-1">Copy hash</span>
            </div>
            <div className="flex items-center space-x-1">
              <Kbd>Esc</Kbd>
              <span className="text-[11px] text-vault-muted font-sans ml-1">Deselect</span>
            </div>
            <div className="flex items-center space-x-1">
              <Kbd>Shift</Kbd>
              <span className="text-white/40 text-[10px]">+</span>
              <Kbd>R</Kbd>
              <span className="text-[11px] text-vault-muted font-sans ml-1">Full Reset</span>
            </div>
          </div>
        )}
      </aside>
    </>
  );
};
