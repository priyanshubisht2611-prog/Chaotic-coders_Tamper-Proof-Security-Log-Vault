import React, { useCallback, useState } from 'react';
import { MotionConfig } from 'framer-motion';
import { Monitor } from 'lucide-react';
import { Hero } from '@/features/hero/Hero';
import { Timeline } from '@/features/timeline/Timeline';
import { AttackOverlay } from '@/features/attack/AttackOverlay';
import { SimulationConfirmModal } from '@/features/verification/SimulationConfirmModal';
import { ResetRequestConfirmModal } from '@/features/verification/ResetRequestConfirmModal';
import { SignInDialog } from '@/features/auth/SignInDialog';
import { Toast } from '@/shared/ui/Toast';
import { CursorFollower } from '@/shared/ui/CursorFollower';
import { useVaultStore } from '@/store/useVaultStore';

export const App: React.FC = () => {
  const [bypassMobileNotice, setBypassMobileNotice] = useState(false);
  const isAttackOverlayOpen = useVaultStore((s) => s.isAttackOverlayOpen);
  const setIsAttackOverlayOpen = useVaultStore((s) => s.setIsAttackOverlayOpen);
  const heroVideoPlaying = useVaultStore((s) => s.heroVideoPlaying);
  const setHeroVideoPlaying = useVaultStore((s) => s.setHeroVideoPlaying);
  const triggerModification = useVaultStore((s) => s.triggerModification);
  const skipSimulationConfirm = useVaultStore((s) => s.skipSimulationConfirm);
  const setPendingSimulationAction = useVaultStore((s) => s.setPendingSimulationAction);
  const glitchActive = useVaultStore((s) => s.glitchActive);
  const toastMessage = useVaultStore((s) => s.toastMessage);
  const toastType = useVaultStore((s) => s.toastType);
  const setToastMessage = useVaultStore((s) => s.setToastMessage);
  const dataMode = useVaultStore((s) => s.dataMode);

  // Same store action as the control bar buttons, so both entry points behave identically.
  const askSimulation = useCallback(
    (kind: 'tamper' | 'delete') => {
      if (skipSimulationConfirm) void triggerModification(kind);
      else setPendingSimulationAction(kind);
    },
    [skipSimulationConfirm, triggerModification, setPendingSimulationAction],
  );
  const handleSimulateAttack = useCallback(() => askSimulation('tamper'), [askSimulation]);
  const handleSimulateDeletion = useCallback(() => askSimulation('delete'), [askSimulation]);
  const closeToast = useCallback(() => setToastMessage(null), [setToastMessage]);

  const handleCloseAttack = useCallback(() => {
    setIsAttackOverlayOpen(false);
  }, [setIsAttackOverlayOpen]);

  const handleHeroPlaying = useCallback(() => {
    setHeroVideoPlaying(true);
  }, [setHeroVideoPlaying]);

  return (
    // reducedMotion="user": framer-motion skips transform animations when the OS asks for less motion.
    <MotionConfig reducedMotion="user">
      {/* Custom Glowing Cursor Follower (Phase 5) */}
      <CursorFollower />

      {/* Operational Safeguard Confirmation Modal for Destructive Testing */}
      <SimulationConfirmModal />
      <ResetRequestConfirmModal />
      <SignInDialog />

      {/* 0.4s Red Glitch overlay on non-cinematic modifications */}
      {glitchActive && (
        <div
          aria-hidden="true"
          className="fixed inset-0 z-[9998] pointer-events-none bg-[#e11d2e]/30 border-4 border-[#e11d2e] motion-safe:animate-pulse"
        />
      )}

      {/* Global toast; the store sets its style with the message (success, error, ...) */}
      <Toast
        message={toastMessage}
        onClose={closeToast}
        type={toastType}
        duration={5000}
      />

      {/* Below 1024px: Notice with 1-tap Proceed button for Mobile */}
      {!bypassMobileNotice && (
        <div className="flex lg:hidden fixed inset-0 z-[9999] bg-[#070b14] items-center justify-center p-6 text-center">
          <div className="max-w-md w-full p-8 rounded-2xl bg-[#0d1527] border border-white/10 shadow-2xl">
            <div className="w-14 h-14 mx-auto mb-4 rounded-2xl bg-[#2f6bff]/20 border border-[#2f6bff]/40 flex items-center justify-center text-[#2f6bff]">
              <Monitor className="w-7 h-7" />
            </div>
            <h2 className="font-heading font-black text-xl text-white tracking-wide uppercase">
              Sentinel Vault
            </h2>
            <p className="mt-2 text-xs text-vault-muted font-sans leading-relaxed">
              Designed for desktop monitors, but you can proceed to enable phone push alerts, test the siren, and monitor the vault.
            </p>
            <div className="mt-6 flex flex-col gap-3">
              <button
                type="button"
                onClick={() => setBypassMobileNotice(true)}
                className="w-full py-3.5 px-5 rounded-xl bg-gradient-to-r from-[#2f6bff] to-[#1a4cd8] text-white font-heading font-bold text-sm tracking-wider uppercase shadow-lg shadow-[#2f6bff]/30 hover:opacity-90 active:scale-95 transition-all"
              >
                Proceed to Dashboard & Alerts →
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Dashboard (Responsive) */}
      <div className={bypassMobileNotice ? "flex min-h-screen bg-[#070b14] text-white flex-col font-sans selection:bg-[#2f6bff] selection:text-white w-full overflow-x-auto" : "hidden lg:flex min-h-screen bg-[#070b14] text-white flex-col font-sans selection:bg-[#2f6bff] selection:text-white"}>
        {/* Attack Overlay - Mounted once, fixed above everything */}
        <AttackOverlay
          isOpen={isAttackOverlayOpen}
          onClose={handleCloseAttack}
          canPreloadVillain={heroVideoPlaying}
        />

        {/* Hero Section */}
        <Hero
          onSimulateAttack={handleSimulateAttack}
          onSimulateDeletion={dataMode === 'demo' ? handleSimulateDeletion : undefined}
          onHeroPlaying={handleHeroPlaying}
        />

        {/* Timeline Section */}
        <Timeline />

        {/* Footer */}
        <footer className="w-full py-8 border-t border-white/5 text-center text-xs text-vault-muted font-mono">
          SENTINEL VAULT // SHA-256 HASH-CHAINED WINDOWS, ANCHORED ON-CHAIN IN MERKLE BATCHES
        </footer>
      </div>
    </MotionConfig>
  );
};
