/**
 * NotificationPanel.tsx — browser push notifications and the alarm siren.
 *
 *  1. Enable push (only when Firebase is configured in .env.local)
 *  2. Register this device with the backend (operator role)
 *  3. Send a test push: reported as sent ONLY when the backend says it was
 *  4. Siren: plays automatically on an integrity problem only if the user
 *     turned sound on (ControlBar), and can always be silenced here.
 */

import React, { useState, useEffect, useCallback } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Bell,
  BellOff,
  BellRing,
  Volume2,
  VolumeX,
  Send,
  Loader2,
  CheckCircle2,
  XCircle,
  ChevronDown,
  ChevronUp,
  Smartphone,
  Shield,
} from 'lucide-react';
import {
  requestNotificationPermission,
  onForegroundMessage,
  getNotificationPermission,
  isFirebaseConfigured,
} from '@/services/firebase';
import { startAlarm, stopAlarm, playAlertBeep, isAlarmActive } from '@/services/alarm';
import { registerFcmToken, sendPushAlert } from '@/services/apiClient';
import { hasRole } from '@/services/session';
import { useVaultStore, describeError } from '@/store/useVaultStore';

// ── Types ──────────────────────────────────────────────────────────────────────

type PermState = 'unsupported' | 'default' | 'granted' | 'denied';
type RegisterState = 'idle' | 'loading' | 'success' | 'error';

const NOTIFICATION_ICON = '/icon-192.png';

// ── Component ──────────────────────────────────────────────────────────────────

export const NotificationPanel: React.FC = () => {
  const [isExpanded, setIsExpanded] = useState(false);
  const [permState, setPermState] = useState<PermState>('default');
  const [fcmToken, setFcmToken] = useState<string | null>(null);
  const [registerState, setRegisterState] = useState<RegisterState>('idle');
  const [alarmOn, setAlarmOn] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [isSendingTest, setIsSendingTest] = useState(false);

  const windows = useVaultStore((s) => s.windows);
  const addEvent = useVaultStore((s) => s.addEvent);
  const isBackendConnected = useVaultStore((s) => s.isBackendConnected);
  const session = useVaultStore((s) => s.session);
  const soundEnabled = useVaultStore((s) => s.soundEnabled);
  const firebaseReady = isFirebaseConfigured();
  const canRegister = isBackendConnected && hasRole(session, 'operator');

  const isAnomalous = windows.some(
    (w) => w.status === 'tampered' || w.status === 'missing',
  );

  // ── Init ─────────────────────────────────────────────────────────────────────

  useEffect(() => {
    const perm = getNotificationPermission();
    setPermState(perm);
  }, []);

  // ── Auto-alarm on anomaly ─────────────────────────────────────────────────────

  useEffect(() => {
    if (isAnomalous) {
      // Sound only with the user's opt-in (sound toggle in the control bar).
      if (soundEnabled && !isAlarmActive()) {
        startAlarm();
        setAlarmOn(true);
        addEvent('Alarm: integrity problem detected, siren on', 'error');
      }
      if (permState === 'granted') {
        try {
          new Notification('Sentinel Vault: integrity problem', {
            body: 'A log window is tampered or missing.',
            icon: NOTIFICATION_ICON,
            tag: 'sentinel-breach',
          });
        } catch {
          // Notification API may be blocked
        }
      }
    } else if (isAlarmActive()) {
      stopAlarm();
      setAlarmOn(false);
      addEvent('Alarm cleared: no tampered or missing windows', 'success');
    }
  }, [isAnomalous, permState, addEvent, soundEnabled]);

  // Muting must silence a siren that is already playing.
  useEffect(() => {
    if (!soundEnabled && isAlarmActive()) {
      stopAlarm();
      setAlarmOn(false);
    }
  }, [soundEnabled]);

  // ── Foreground FCM message handler ───────────────────────────────────────────

  useEffect(() => {
    if (!firebaseReady) return;
    const unsub = onForegroundMessage((payload) => {
      if (useVaultStore.getState().soundEnabled) playAlertBeep();
      addEvent(`Push notification received: ${payload.notification?.title ?? 'Alert'}`, 'warning');
      setStatusMsg(payload.notification?.body ?? 'Alert received');
    });
    return unsub;
  }, [addEvent, firebaseReady]);

  // ── Handlers ─────────────────────────────────────────────────────────────────

  const handleEnableNotifications = useCallback(async () => {
    if (!firebaseReady) {
      setStatusMsg('Firebase is not configured: fill in VITE_FIREBASE_* in frontend/.env.local (see .env.example).');
      return;
    }
    setRegisterState('loading');
    setStatusMsg('Requesting permission…');

    const token = await requestNotificationPermission();
    const perm = getNotificationPermission();
    setPermState(perm as PermState);

    if (!token) {
      setRegisterState('error');
      setStatusMsg(
        perm === 'denied'
          ? 'Permission denied. Enable notifications in browser settings.'
          : 'Could not obtain FCM token. Check Firebase config.',
      );
      return;
    }

    setFcmToken(token);
    if (!canRegister) {
      setRegisterState('error');
      setStatusMsg(
        isBackendConnected
          ? 'Token obtained. Sign in as operator to register this device with the backend.'
          : 'Backend offline: this device is not registered for alerts.',
      );
      return;
    }
    setStatusMsg('Registering device with backend…');
    try {
      const res = await registerFcmToken(token);
      setRegisterState('success');
      addEvent('Push notifications enabled: device registered', 'success');
      setStatusMsg(res.message ?? 'Device registered for breach alerts.');
    } catch (err) {
      setRegisterState('error');
      setStatusMsg(`Registration failed: ${describeError(err)}`);
    }
  }, [addEvent, isBackendConnected, canRegister, firebaseReady]);

  const handleTestAlert = useCallback(async () => {
    if (!fcmToken) return;
    setIsSendingTest(true);
    setStatusMsg('Sending test notification…');
    try {
      const res = await sendPushAlert({
        token: fcmToken,
        title: 'Sentinel Vault test alert',
        body: 'Push notifications reach this device.',
        severity: 'test',
      });
      addEvent(`Test push delivered to ${res.sent} device(s)`, 'info');
      setStatusMsg(res.message ?? `Delivered to ${res.sent} device(s).`);
    } catch (err) {
      // e.g. 200 {success:false, message:"Firebase Admin SDK not configured..."}
      setStatusMsg(`Test alert not sent: ${describeError(err)}`);
    } finally {
      setIsSendingTest(false);
    }
  }, [fcmToken, addEvent]);

  const handleToggleAlarm = useCallback(() => {
    if (alarmOn) {
      stopAlarm();
      setAlarmOn(false);
      addEvent('Alarm silenced', 'info');
    } else {
      startAlarm();
      setAlarmOn(true);
      addEvent('Alarm test started', 'warning');
    }
  }, [alarmOn, addEvent]);

  // ── Derived UI state ──────────────────────────────────────────────────────────

  const tokenShort = fcmToken ? `${fcmToken.slice(0, 16)}…${fcmToken.slice(-8)}` : null;

  const permColor =
    permState === 'granted'
      ? 'text-emerald-400 border-emerald-500/40 bg-emerald-500/10'
      : permState === 'denied'
        ? 'text-red-400 border-red-500/40 bg-red-500/10'
        : 'text-amber-400 border-amber-500/40 bg-amber-500/10';

  const permLabel =
    permState === 'granted' ? 'Allowed' : permState === 'denied' ? 'Blocked' : 'Not Set';

  return (
    <div
      className={`w-full rounded-2xl border transition-all duration-300 overflow-hidden ${
        isAnomalous
          ? 'border-[#e11d2e]/40 bg-gradient-to-r from-[#e11d2e]/10 via-[#0d1527] to-[#070b14] shadow-[0_0_24px_rgba(225,29,46,0.15)]'
          : 'border-white/10 bg-[#0d1527]/70'
      }`}
    >
      {/* ── Header ─────────────────────────────────────────────────────────── */}
      <button
        type="button"
        onClick={() => setIsExpanded((v) => !v)}
        className="w-full flex items-center justify-between px-5 py-3.5 text-left hover:bg-white/3 transition-colors group"
        aria-expanded={isExpanded}
      >
        <div className="flex items-center space-x-3">
          {/* Animated bell icon */}
          <div
            className={`p-2 rounded-xl border flex items-center justify-center ${
              alarmOn
                ? 'bg-[#e11d2e]/20 border-[#e11d2e]/50 text-[#ff4d5a] shadow-[0_0_12px_rgba(225,29,46,0.3)]'
                : permState === 'granted'
                  ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                  : 'bg-white/5 border-white/10 text-white/50'
            }`}
          >
            {alarmOn ? (
              <BellRing className="w-4 h-4 motion-safe:animate-bounce" />
            ) : permState === 'granted' ? (
              <Bell className="w-4 h-4" />
            ) : (
              <BellOff className="w-4 h-4" />
            )}
          </div>

          <div>
            <div className="flex items-center space-x-2">
              <span className="text-[10px] font-mono uppercase tracking-widest text-white/50">
                Push Notifications
              </span>
              {alarmOn && (
                <span className="text-[10px] font-mono px-2 py-0.5 rounded font-bold uppercase tracking-wider bg-[#e11d2e]/25 text-[#ff4d5a] border border-[#e11d2e]/40 motion-safe:animate-pulse">
                  ALARM ACTIVE
                </span>
              )}
            </div>
            <p className="text-sm font-heading font-bold text-white uppercase tracking-wide">
              Alert & Siren Control
            </p>
          </div>
        </div>

        <div className="flex items-center space-x-3">
          {/* Permission badge */}
          <span
            className={`hidden sm:flex items-center space-x-1 text-[10px] font-mono px-2 py-1 rounded border uppercase tracking-wider ${permColor}`}
          >
            <Shield className="w-2.5 h-2.5" />
            <span>{permLabel}</span>
          </span>

          {isExpanded ? (
            <ChevronUp className="w-4 h-4 text-white/40 group-hover:text-white/70 transition-colors" />
          ) : (
            <ChevronDown className="w-4 h-4 text-white/40 group-hover:text-white/70 transition-colors" />
          )}
        </div>
      </button>

      {/* ── Body ───────────────────────────────────────────────────────────── */}
      <AnimatePresence initial={false}>
        {isExpanded && (
          <motion.div
            key="panel-body"
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.25, ease: 'easeInOut' }}
            className="overflow-hidden"
          >
            <div className="px-5 pb-5 pt-1 space-y-4 border-t border-white/5">
              {/* ── Alarm Siren Toggle ── */}
              <div className="flex items-center justify-between p-3.5 rounded-xl bg-black/30 border border-white/5">
                <div className="flex items-center space-x-3">
                  {alarmOn ? (
                    <Volume2 className="w-4 h-4 text-[#ff4d5a] motion-safe:animate-pulse" />
                  ) : (
                    <VolumeX className="w-4 h-4 text-white/40" />
                  )}
                  <div>
                    <p className="text-xs font-heading font-bold text-white uppercase">
                      Vault Alarm Siren
                    </p>
                    <p className="text-[10px] text-white/50">
                      {alarmOn
                        ? 'Siren running: click to silence'
                        : soundEnabled
                          ? 'Plays automatically on an integrity problem'
                          : 'Muted: no automatic siren (turn sound on in the control bar)'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleToggleAlarm}
                  className={`px-3 py-1.5 rounded-lg text-xs font-heading font-bold uppercase tracking-wider border transition-all ${
                    alarmOn
                      ? 'bg-[#e11d2e]/20 border-[#e11d2e]/50 text-[#ff4d5a] hover:bg-[#e11d2e]/30'
                      : 'bg-white/5 border-white/10 text-white/70 hover:bg-white/10 hover:text-white'
                  }`}
                >
                  {alarmOn ? 'Silence' : 'Trigger'}
                </button>
              </div>

              {/* ── Push Notification Enable ── */}
              <div className="flex items-center justify-between p-3.5 rounded-xl bg-black/30 border border-white/5">
                <div className="flex items-center space-x-3">
                  <Smartphone className="w-4 h-4 text-[#2f6bff]" />
                  <div>
                    <p className="text-xs font-heading font-bold text-white uppercase">
                      Browser Push Notifications
                    </p>
                    <p className="text-[10px] text-white/50">
                      {!firebaseReady
                        ? 'Firebase not configured (see frontend/.env.example)'
                        : fcmToken
                          ? `Token: ${tokenShort}`
                          : 'Enable to receive breach alerts'}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleEnableNotifications}
                  disabled={
                    !firebaseReady ||
                    registerState === 'loading' ||
                    permState === 'denied' ||
                    registerState === 'success'
                  }
                  className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-heading font-bold uppercase tracking-wider border transition-all disabled:opacity-50 disabled:cursor-not-allowed ${
                    registerState === 'success'
                      ? 'bg-emerald-500/20 border-emerald-500/40 text-emerald-400'
                      : permState === 'denied'
                        ? 'bg-red-500/10 border-red-500/30 text-red-400'
                        : 'bg-[#2f6bff]/20 border-[#2f6bff]/40 text-[#2f6bff] hover:bg-[#2f6bff]/30'
                  }`}
                >
                  {registerState === 'loading' ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : registerState === 'success' ? (
                    <CheckCircle2 className="w-3 h-3" />
                  ) : registerState === 'error' ? (
                    <XCircle className="w-3 h-3" />
                  ) : (
                    <Bell className="w-3 h-3" />
                  )}
                  <span>
                    {registerState === 'success'
                      ? 'Registered'
                      : permState === 'denied'
                        ? 'Blocked'
                        : 'Enable'}
                  </span>
                </button>
              </div>

              {/* ── Test Alert ── */}
              {fcmToken && (
                <div className="flex items-center justify-between p-3.5 rounded-xl bg-black/30 border border-white/5">
                  <div className="flex items-center space-x-3">
                    <Send className="w-4 h-4 text-amber-400" />
                    <div>
                      <p className="text-xs font-heading font-bold text-white uppercase">
                        Send Test Alert
                      </p>
                      <p className="text-[10px] text-white/50">
                        Fire a test push notification via backend
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={handleTestAlert}
                    disabled={isSendingTest || !canRegister}
                    title={!canRegister ? 'Needs a live backend and operator sign-in' : 'Send test push'}
                    className="flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-heading font-bold uppercase tracking-wider border transition-all bg-amber-500/10 border-amber-500/30 text-amber-400 hover:bg-amber-500/20 disabled:opacity-40 disabled:cursor-not-allowed"
                  >
                    {isSendingTest ? (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    ) : (
                      <Send className="w-3 h-3" />
                    )}
                    <span>Test Push</span>
                  </button>
                </div>
              )}

              {/* ── Status Message ── */}
              <AnimatePresence>
                {statusMsg && (
                  <motion.p
                    key="status"
                    initial={{ opacity: 0, y: -4 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0 }}
                    className="text-[11px] font-mono text-white/60 px-1"
                  >
                    {statusMsg}
                  </motion.p>
                )}
              </AnimatePresence>

              {/* ── How it works note ── */}
              <div className="text-[10px] font-mono text-white/30 leading-relaxed pt-1 border-t border-white/5">
                The backend sends breach alerts through Firebase Cloud Messaging to registered
                devices when it detects a tampered or missing window. The siren only plays here
                when sound is turned on.
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};
