import React, { useEffect, useCallback } from 'react';
import { motion } from 'framer-motion';
import {
  CheckCircle2,
  Zap,
  Trash2,
  RotateCcw,
  Loader2,
  Download,
  Shield,
  Cloud,
  Wifi,
  WifiOff,
  Link2,
  Link2Off,
  Volume2,
  VolumeX,
  Keyboard,
  LogIn,
  LogOut,
  UserCheck,
} from 'lucide-react';
import {
  useVaultStore,
  generateAuditManifest,
  selectTamperedCount,
  selectMissingCount,
  SimulationKind,
} from '@/store/useVaultStore';
import { hasRole } from '@/services/session';
import { shouldIgnoreShortcut } from '@/shared/keyboard';
import { Kbd } from '@/features/timeline/WindowDetailsPanel';

const BUTTON_BASE =
  'flex items-center space-x-2 px-3.5 py-2 rounded-xl text-xs font-heading font-bold uppercase tracking-wider transition-all shadow-md focus:outline-none focus-visible:ring-2';
const BUTTON_DISABLED = 'opacity-40 cursor-not-allowed bg-white/5 text-white/50 border border-white/5';
const CHIP = 'flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg border text-[10px] uppercase tracking-wider';

export const ControlBar: React.FC = () => {
  const isScanning = useVaultStore((s) => s.isScanning);
  const scanningIndex = useVaultStore((s) => s.scanningIndex);
  const windowCount = useVaultStore((s) => s.windows.length);
  const isModifying = useVaultStore((s) => s.isModifying);
  const isAttackOverlayOpen = useVaultStore((s) => s.isAttackOverlayOpen);
  const skipSimulationConfirm = useVaultStore((s) => s.skipSimulationConfirm);
  const setPendingSimulationAction = useVaultStore((s) => s.setPendingSimulationAction);
  const startVerification = useVaultStore((s) => s.startVerification);
  const triggerModification = useVaultStore((s) => s.triggerModification);
  const askResetDemo = useVaultStore((s) => s.askResetDemo);
  const statusError = useVaultStore((s) => s.error);
  const cloudSync = useVaultStore((s) => s.cloudSync);
  const isSyncing = useVaultStore((s) => s.isSyncing);
  const dataMode = useVaultStore((s) => s.dataMode);
  const chain = useVaultStore((s) => s.chain);
  const llmAvailable = useVaultStore((s) => s.llmAvailable);
  const session = useVaultStore((s) => s.session);
  const setSignInOpen = useVaultStore((s) => s.setSignInOpen);
  const signOut = useVaultStore((s) => s.signOut);
  const initBackendConnection = useVaultStore((s) => s.initBackendConnection);
  const shortcutsEnabled = useVaultStore((s) => s.shortcutsEnabled);
  const setShortcutsEnabled = useVaultStore((s) => s.setShortcutsEnabled);
  const soundEnabled = useVaultStore((s) => s.soundEnabled);
  const setSoundEnabled = useVaultStore((s) => s.setSoundEnabled);

  const tamperedCount = useVaultStore(selectTamperedCount);
  const missingCount = useVaultStore(selectMissingCount);

  const isLive = dataMode === 'live';
  const canOperate = !isLive || hasRole(session, 'operator');
  const busy = isScanning || isModifying;

  const askSimulation = useCallback(
    (kind: SimulationKind) => {
      if (busy) return;
      if (skipSimulationConfirm) void triggerModification(kind);
      else setPendingSimulationAction(kind);
    },
    [busy, skipSimulationConfirm, triggerModification, setPendingSimulationAction],
  );

  const handleVerify = useCallback(() => {
    if (!busy) void startVerification();
  }, [busy, startVerification]);

  // Live mode opens a confirmation first (ResetRequestConfirmModal): one stray
  // keypress must never file a server-side request.
  const handleReset = useCallback(() => {
    if (!busy) void askResetDemo();
  }, [busy, askResetDemo]);

  const handleExport = useCallback(() => {
    try {
      const manifest = generateAuditManifest(useVaultStore.getState());
      const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `sentinel-vault-export-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      useVaultStore.getState().addEvent('Dashboard state exported (unsigned JSON)', 'info');
      useVaultStore.getState().setToastMessage('Exported an unsigned JSON snapshot of the dashboard', 'success');
    } catch {
      useVaultStore.getState().setToastMessage('Failed to export the JSON snapshot', 'error');
    }
  }, []);

  const handleCloudSync = useCallback(() => {
    void cloudSync();
  }, [cloudSync]);

  // Single-key shortcuts: V, A, D, R, E, S. Off when disabled, while typing, or in dialogs.
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (shouldIgnoreShortcut(e, shortcutsEnabled) || e.shiftKey) return;
      if (isAttackOverlayOpen || busy) return;
      const actions: Record<string, () => void> = {
        v: handleVerify,
        a: () => askSimulation('tamper'),
        d: () => {
          if (!isLive) askSimulation('delete');
        },
        r: handleReset,
        e: handleExport,
        s: () => {
          if (isLive) handleCloudSync();
        },
      };
      const action = actions[e.key.toLowerCase()];
      if (action) {
        e.preventDefault();
        action();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [shortcutsEnabled, isAttackOverlayOpen, busy, isLive, handleVerify, askSimulation, handleReset, handleExport, handleCloudSync]);

  const k = (key: string) => (shortcutsEnabled ? <Kbd>{key}</Kbd> : null);

  return (
    <aside
      aria-label="Dashboard controls"
      className="sticky top-0 z-30 w-full mb-6 py-3 px-6 rounded-2xl bg-[#0d1527]/90 backdrop-blur-md border border-white/10 shadow-[0_8px_32px_rgba(0,0,0,0.5)] flex flex-wrap items-center justify-between gap-4"
    >
      <div className="flex flex-wrap items-center gap-3">
        <motion.button
          type="button"
          whileHover={!busy ? { scale: 1.02 } : {}}
          whileTap={!busy ? { scale: 0.98 } : {}}
          onClick={handleVerify}
          disabled={busy}
          className={`${BUTTON_BASE} focus-visible:ring-emerald-400 ${
            isScanning
              ? 'bg-emerald-500/30 text-emerald-300 border border-emerald-500/50 cursor-wait'
              : busy
                ? BUTTON_DISABLED
                : 'bg-emerald-600 hover:bg-emerald-500 text-white border border-emerald-400/40'
          }`}
        >
          {isScanning ? <Loader2 className="w-4 h-4 animate-spin" /> : <CheckCircle2 className="w-4 h-4" />}
          <span>Verify Logs</span>
          {k('V')}
        </motion.button>

        <motion.button
          type="button"
          whileHover={!busy ? { scale: 1.02 } : {}}
          whileTap={!busy ? { scale: 0.98 } : {}}
          onClick={() => askSimulation('tamper')}
          disabled={busy}
          title={canOperate ? 'Change one log line in a window' : 'Needs operator role: sign in first'}
          className={`${BUTTON_BASE} focus-visible:ring-[#e11d2e] ${
            busy ? BUTTON_DISABLED : 'bg-[#e11d2e] hover:bg-[#ff2a3c] text-white border border-red-400/40'
          }`}
        >
          <Zap className="w-4 h-4 text-yellow-300" />
          <span>Simulate Attack</span>
          {k('A')}
        </motion.button>

        {!isLive && (
          <motion.button
            type="button"
            whileHover={!busy ? { scale: 1.02 } : {}}
            whileTap={!busy ? { scale: 0.98 } : {}}
            onClick={() => askSimulation('delete')}
            disabled={busy}
            title="Demo data only: remove a window's local record"
            className={`${BUTTON_BASE} focus-visible:ring-amber-400 ${
              busy
                ? BUTTON_DISABLED
                : 'bg-neutral-800 hover:bg-neutral-700 text-neutral-200 border border-white/10 hover:border-amber-500/50'
            }`}
          >
            <Trash2 className="w-4 h-4 text-amber-400" />
            <span>Simulate Deletion</span>
            {k('D')}
          </motion.button>
        )}

        <motion.button
          type="button"
          whileHover={!busy ? { scale: 1.02 } : {}}
          whileTap={!busy ? { scale: 0.98 } : {}}
          onClick={handleReset}
          disabled={busy}
          title={
            isLive
              ? 'Asks for confirmation, then files a reset_demo request; a different admin must approve it'
              : 'Restore the demo data'
          }
          className={`${BUTTON_BASE} focus-visible:ring-[#2f6bff] ${
            busy
              ? BUTTON_DISABLED
              : 'bg-[#2f6bff]/20 hover:bg-[#2f6bff]/30 text-[#7fa4ff] hover:text-white border border-[#2f6bff]/40'
          }`}
        >
          <RotateCcw className="w-4 h-4" />
          <span>{isLive ? 'Request Reset' : 'Reset Demo'}</span>
          {k('R')}
        </motion.button>

        {isLive && (
          <motion.button
            type="button"
            whileHover={!isSyncing ? { scale: 1.02 } : {}}
            whileTap={!isSyncing ? { scale: 0.98 } : {}}
            onClick={handleCloudSync}
            disabled={isSyncing}
            title="Upload sealed windows to the configured S3 bucket"
            className={`${BUTTON_BASE} focus-visible:ring-sky-400 ${
              isSyncing
                ? 'bg-sky-500/20 text-sky-300 border border-sky-500/40 cursor-wait'
                : 'bg-sky-600/20 hover:bg-sky-500/30 text-sky-300 border border-sky-500/40'
            }`}
          >
            {isSyncing ? <Loader2 className="w-4 h-4 animate-spin" /> : <Cloud className="w-4 h-4" />}
            <span>Sync Cloud</span>
            {k('S')}
          </motion.button>
        )}

        <motion.button
          type="button"
          whileHover={{ scale: 1.02 }}
          whileTap={{ scale: 0.98 }}
          onClick={handleExport}
          title="Download what the dashboard shows as unsigned JSON"
          className={`${BUTTON_BASE} bg-white/5 hover:bg-white/10 text-white/80 hover:text-white border border-white/10 focus-visible:ring-white`}
        >
          <Download className="w-3.5 h-3.5 text-emerald-400" />
          <span>Export JSON</span>
          {k('E')}
        </motion.button>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-xs font-mono">
        {isLive ? (
          <span className={`${CHIP} bg-emerald-500/10 border-emerald-500/30 text-emerald-400`}>
            <Wifi className="w-3 h-3" aria-hidden="true" />
            <span>Live backend</span>
          </span>
        ) : (
          <button
            type="button"
            onClick={() => void initBackendConnection()}
            title="Backend unreachable. Click to try connecting again."
            className={`${CHIP} bg-amber-500/10 border-amber-500/30 text-amber-300 hover:bg-amber-500/20`}
          >
            <WifiOff className="w-3 h-3" aria-hidden="true" />
            <span>Demo data · retry</span>
          </button>
        )}

        <span
          className={`${CHIP} ${
            chain.connected
              ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
              : 'bg-white/5 border-white/10 text-white/50'
          }`}
          title={chain.reason ?? (chain.address ? `Contract ${chain.address}` : undefined)}
        >
          {chain.connected ? <Link2 className="w-3 h-3" aria-hidden="true" /> : <Link2Off className="w-3 h-3" aria-hidden="true" />}
          <span>
            {chain.connected
              ? `Chain ${chain.chainId ?? '?'}${isLive ? '' : ' (simulated)'}`
              : `Chain offline${chain.reason ? `: ${chain.reason}` : ''}`}
          </span>
        </span>

        {isLive && (
          <span
            className={`${CHIP} ${
              llmAvailable ? 'bg-purple-500/10 border-purple-500/30 text-purple-300' : 'bg-white/5 border-white/5 text-white/40'
            }`}
          >
            <Shield className="w-3 h-3" aria-hidden="true" />
            <span>{llmAvailable ? 'AI online' : 'AI offline'}</span>
          </span>
        )}

        <button
          type="button"
          onClick={() => setSoundEnabled(!soundEnabled)}
          aria-pressed={soundEnabled}
          title={soundEnabled ? 'Mute alarm sounds' : 'Allow alarm sounds'}
          className={`${CHIP} bg-white/5 border-white/10 text-white/70 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-white`}
        >
          {soundEnabled ? <Volume2 className="w-3 h-3" aria-hidden="true" /> : <VolumeX className="w-3 h-3" aria-hidden="true" />}
          <span>{soundEnabled ? 'Sound on' : 'Muted'}</span>
        </button>

        <button
          type="button"
          onClick={() => setShortcutsEnabled(!shortcutsEnabled)}
          aria-pressed={shortcutsEnabled}
          title="Single-key keyboard shortcuts"
          className={`${CHIP} bg-white/5 border-white/10 text-white/70 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-white`}
        >
          <Keyboard className="w-3 h-3" aria-hidden="true" />
          <span>Shortcuts {shortcutsEnabled ? 'on' : 'off'}</span>
        </button>

        {isLive &&
          (session ? (
            <span className={`${CHIP} bg-[#2f6bff]/10 border-[#2f6bff]/30 text-[#9db8ff]`}>
              <UserCheck className="w-3 h-3" aria-hidden="true" />
              <span>
                {session.principal} · {session.role}
              </span>
              <button
                type="button"
                onClick={signOut}
                className="ml-1 inline-flex items-center space-x-1 text-white/70 hover:text-white underline-offset-2 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-white rounded"
              >
                <LogOut className="w-3 h-3" aria-hidden="true" />
                <span>Sign out</span>
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => setSignInOpen(true)}
              className={`${CHIP} bg-[#2f6bff]/20 border-[#2f6bff]/40 text-white hover:bg-[#2f6bff]/30 focus:outline-none focus-visible:ring-2 focus-visible:ring-white`}
            >
              <LogIn className="w-3 h-3" aria-hidden="true" />
              <span>Sign in</span>
            </button>
          ))}

        {isScanning ? (
          <span className={`${CHIP} bg-emerald-500/10 border-emerald-500/30 text-emerald-400`} role="status">
            Scanning window {scanningIndex ?? '-'} ({windowCount} total)
          </span>
        ) : statusError ? (
          <span className={`${CHIP} bg-[#e11d2e]/10 border-[#e11d2e]/40 text-[#ff4d5a] font-bold`} role="status">
            Window status unavailable
          </span>
        ) : tamperedCount > 0 || missingCount > 0 ? (
          <span className={`${CHIP} bg-[#e11d2e]/10 border-[#e11d2e]/40 text-[#ff4d5a] font-bold`} role="status">
            {tamperedCount} tampered, {missingCount} missing
          </span>
        ) : (
          <span className={`${CHIP} bg-emerald-500/10 border-emerald-500/20 text-emerald-400`} role="status">
            No integrity problems ({windowCount} windows)
          </span>
        )}
      </div>
    </aside>
  );
};
