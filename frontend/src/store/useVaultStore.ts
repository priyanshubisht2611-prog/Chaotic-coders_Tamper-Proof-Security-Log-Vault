/**
 * useVaultStore.ts — the single client-side store.
 *
 * Rules that keep the dashboard honest:
 *  - window data only ever comes from repository.getSnapshot() (the backend's
 *    /api/status in live mode); actions re-read it instead of patching windows;
 *  - in live mode nothing is deleted or reset from the browser: a reset is a
 *    dual-custody request a second admin approves (docs/API.md);
 *  - demo data is used only when no backend answers at all, and the UI says so;
 *    a backend that answers with an error is shown as an error (fail closed),
 *    never replaced by healthy-looking demo windows.
 */
import { create } from 'zustand';
import { ChainState, LogWindow, VaultSnapshot, WindowStatus, currentHash, STATUS_LABEL } from '@/types/log';
import { LogRepository, ThreatReport } from '@/services/logRepository';
import { defaultLogRepository } from '@/services/mockLogRepository';
import { apiLogRepository } from '@/services/apiLogRepository';
import {
  ApiError,
  Approval,
  isBackendUnreachable,
  approveAction,
  fetchLlmStatus,
  fetchPendingApprovals,
  fetchSession,
  rejectAction,
  triggerCloudSync,
} from '@/services/apiClient';
import {
  Role,
  Session,
  clearStoredApiKey,
  getStoredApiKey,
  hasRole,
  isRole,
  storeApiKey,
} from '@/services/session';
import { loadPreference, savePreference } from '@/services/preferences';
import type { ToastType } from '@/shared/ui/Toast';

const SESSION_STORAGE_KEY = 'vault_villain_played';

export const getInitialVillainPlayed = (): boolean => {
  try {
    return typeof window !== 'undefined' && sessionStorage.getItem(SESSION_STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
};

export const setStoredVillainPlayed = (played: boolean): void => {
  try {
    if (typeof window !== 'undefined') {
      if (played) {
        sessionStorage.setItem(SESSION_STORAGE_KEY, 'true');
      } else {
        sessionStorage.removeItem(SESSION_STORAGE_KEY);
      }
    }
  } catch {
    // Ignore storage errors in restricted contexts
  }
};

export interface VaultEvent {
  id: string;
  timestamp: string; // HH:mm:ss format
  message: string;
  type: 'info' | 'warning' | 'error' | 'success';
}

export type StatusFilter = 'all' | WindowStatus;
export type SimulationKind = 'tamper' | 'delete';

const formatEventTime = (): string => new Date().toTimeString().split(' ')[0];

const OFFLINE_CHAIN: ChainState = { connected: false, chainId: null, address: null, reason: null };

/**
 * State for the global toast: the message and its style. Every toast states its
 * type, so a success (e.g. an approved request) is never shown in the red error
 * style and an error is never shown as a success.
 */
export const toast = (message: string, type: ToastType) => ({ toastMessage: message, toastType: type });

/** Turn any thrown value into a sentence for a toast. */
export function describeError(err: unknown, fallback = 'Request failed'): string {
  if (err instanceof ApiError) {
    if (err.status === 0) return 'Backend unreachable';
    if (err.status === 401) return `Not signed in or key not accepted: ${err.message}`;
    if (err.status === 403) return `Your role is not allowed to do this: ${err.message}`;
    return err.message;
  }
  return err instanceof Error ? err.message : fallback;
}

const scrollToWindow = (id: number) => {
  if (typeof document === 'undefined') return;
  document.getElementById(`window-card-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
};

export interface VaultState {
  // ── Window data (from repository snapshots only) ──
  windows: LogWindow[];
  windowSeconds: number | null;
  chain: ChainState;
  generatedAt: string | null;
  emptyReason: string | null;
  loading: boolean;
  /** True after the first fetch finished (success or error): stops refetch loops. */
  hasLoaded: boolean;
  error: string | null;
  repository: LogRepository;
  dataMode: 'live' | 'demo';

  selectedId: number | null;
  hoveredId: number | null;

  // ── Cinematic / simulation UI ──
  villainPlayed: boolean;
  heroVideoPlaying: boolean;
  isAttackOverlayOpen: boolean;
  attackKind: SimulationKind;
  isModifying: boolean;
  glitchActive: boolean;
  cardGlitchId: number | null;
  toastMessage: string | null;
  /** Style of the global toast: success (green), error (red), warning (amber) or info (blue). */
  toastType: ToastType;
  pendingSimulationAction: SimulationKind | null;
  skipSimulationConfirm: boolean;
  /** Live mode: the "request reset_demo" confirmation dialog is open. */
  isResetConfirmOpen: boolean;

  // ── Backend ──
  isBackendConnected: boolean;
  llmAvailable: boolean;
  llmModel: string | null;
  isSyncing: boolean;

  // ── Session (API key lives in sessionStorage, see services/session.ts) ──
  session: Session | null;
  isSignInOpen: boolean;

  // ── Verification sweep & events ──
  events: VaultEvent[];
  isScanning: boolean;
  scanningIndex: number | null; // id of the window the beam is over
  /** Delay per window during the visual sweep; tests set 0. */
  scanStepMs: number;

  statusFilter: StatusFilter;
  windowSearchQuery: string;

  // ── Threat detections (/api/user-scores) ──
  threats: ThreatReport | null;
  threatsError: string | null;
  threatsLoading: boolean;

  // ── Dual-custody approvals ──
  approvals: Approval[];
  approvalsError: string | null;
  approvalsLoading: boolean;

  // ── Accessibility preferences ──
  shortcutsEnabled: boolean;
  soundEnabled: boolean;

  setSelectedId: (id: number | null) => void;
  setHoveredId: (id: number | null) => void;
  setRepository: (repo: LogRepository) => void;
  setVillainPlayed: (played: boolean) => void;
  setHeroVideoPlaying: (playing: boolean) => void;
  setIsAttackOverlayOpen: (open: boolean) => void;
  /** Show (or with null, clear) the global toast; `type` defaults to 'info'. */
  setToastMessage: (msg: string | null, type?: ToastType) => void;
  setIsModifying: (modifying: boolean) => void;
  addEvent: (message: string, type?: VaultEvent['type']) => void;
  clearEvents: () => void;
  setStatusFilter: (filter: StatusFilter) => void;
  setWindowSearchQuery: (query: string) => void;
  setPendingSimulationAction: (action: SimulationKind | null) => void;
  setSkipSimulationConfirm: (skip: boolean) => void;
  setShortcutsEnabled: (enabled: boolean) => void;
  setSoundEnabled: (enabled: boolean) => void;
  setSignInOpen: (open: boolean) => void;
  setResetConfirmOpen: (open: boolean) => void;

  applySnapshot: (snapshot: VaultSnapshot) => void;
  fetchWindows: () => Promise<void>;
  /** Entry point for "Simulate attack/deletion": checks role, may play the cinematic first. */
  triggerModification: (kind: SimulationKind) => Promise<void>;
  /** Does the actual simulation and refreshes from the repository. */
  runSimulation: (kind: SimulationKind) => Promise<void>;
  startVerification: () => Promise<void>;
  /**
   * Entry point for the Reset button and the R shortcut. Demo data resets at
   * once; live mode first asks for confirmation, because the request is
   * recorded on the server and, once approved, archives the data folder.
   */
  askResetDemo: () => Promise<void>;
  /** Demo: resets at once. Live: files a reset_demo dual-custody request (no confirmation here). */
  resetDemo: () => Promise<void>;
  /** Shift+R: re-enable the cinematic and clear UI state (demo data is reset too). */
  fullReset: () => Promise<void>;
  cloudSync: () => Promise<void>;
  fetchThreats: () => Promise<void>;
  fetchApprovals: () => Promise<void>;
  approve: (approvalId: string) => Promise<void>;
  reject: (approvalId: string, reason: string) => Promise<void>;
  signIn: (apiKey: string) => Promise<void>;
  signOut: () => void;
  restoreSession: () => Promise<void>;
  initBackendConnection: () => Promise<void>;
}

/** UI state that goes back to defaults after a reset. */
const CLEARED_UI = {
  selectedId: null,
  hoveredId: null,
  isModifying: false,
  glitchActive: false,
  cardGlitchId: null,
  isAttackOverlayOpen: false,
  statusFilter: 'all' as StatusFilter,
  windowSearchQuery: '',
};

export const useVaultStore = create<VaultState>((set, get) => {
  /**
   * Live mode needs a signed-in principal with `role`. Returns false (and
   * explains why, opening the sign-in dialog if nobody is signed in) when not.
   * Demo data needs no sign-in.
   */
  const requireRole = (role: Role, what: string): boolean => {
    const { dataMode, session } = get();
    if (dataMode === 'demo' || hasRole(session, role)) return true;
    if (!session) {
      set({ isSignInOpen: true, ...toast(`Sign in as ${role} or higher to ${what}.`, 'warning') });
    } else {
      set(toast(`${session.principal} is ${session.role}; ${what} needs ${role}.`, 'warning'));
    }
    return false;
  };

  return {
    windows: [],
    windowSeconds: null,
    chain: OFFLINE_CHAIN,
    generatedAt: null,
    emptyReason: null,
    loading: false,
    hasLoaded: false,
    error: null,
    repository: defaultLogRepository,
    dataMode: defaultLogRepository.mode,
    selectedId: null,
    hoveredId: null,

    villainPlayed: getInitialVillainPlayed(),
    heroVideoPlaying: false,
    isAttackOverlayOpen: false,
    attackKind: 'tamper',
    isModifying: false,
    glitchActive: false,
    cardGlitchId: null,
    toastMessage: null,
    toastType: 'info',
    pendingSimulationAction: null,
    skipSimulationConfirm: false,
    isResetConfirmOpen: false,

    isBackendConnected: false,
    llmAvailable: false,
    llmModel: null,
    isSyncing: false,

    session: null,
    isSignInOpen: false,

    events: [],
    isScanning: false,
    scanningIndex: null,
    scanStepMs: 170,

    statusFilter: 'all',
    windowSearchQuery: '',

    threats: null,
    threatsError: null,
    threatsLoading: false,

    approvals: [],
    approvalsError: null,
    approvalsLoading: false,

    shortcutsEnabled: loadPreference('shortcutsEnabled'),
    soundEnabled: loadPreference('soundEnabled'),

    setSelectedId: (id) => set({ selectedId: id }),
    setHoveredId: (id) => set({ hoveredId: id }),
    setRepository: (repo) => set({ repository: repo, dataMode: repo.mode }),
    setVillainPlayed: (played) => {
      setStoredVillainPlayed(played);
      set({ villainPlayed: played });
    },
    setHeroVideoPlaying: (playing) => set({ heroVideoPlaying: playing }),
    setIsAttackOverlayOpen: (open) => set({ isAttackOverlayOpen: open }),
    setToastMessage: (msg, type = 'info') => set({ toastMessage: msg, toastType: type }),
    setIsModifying: (modifying) => set({ isModifying: modifying }),
    setStatusFilter: (filter) => set({ statusFilter: filter }),
    setWindowSearchQuery: (query) => set({ windowSearchQuery: query }),
    setPendingSimulationAction: (action) => set({ pendingSimulationAction: action }),
    setSkipSimulationConfirm: (skip) => set({ skipSimulationConfirm: skip }),
    setShortcutsEnabled: (enabled) => {
      savePreference('shortcutsEnabled', enabled);
      set({ shortcutsEnabled: enabled });
    },
    setSoundEnabled: (enabled) => {
      savePreference('soundEnabled', enabled);
      set({ soundEnabled: enabled });
    },
    setSignInOpen: (open) => set({ isSignInOpen: open }),
    setResetConfirmOpen: (open) => set({ isResetConfirmOpen: open }),

    clearEvents: () => set({ events: [] }),

    addEvent: (message, type = 'info') => {
      const newEvent: VaultEvent = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        timestamp: formatEventTime(),
        message,
        type,
      };
      set((state) => ({ events: [newEvent, ...state.events].slice(0, 50) }));
    },

    applySnapshot: (snapshot) => {
      // Remember when this dashboard first saw each problem; the backend does not report it.
      const previous = new Map(get().windows.map((w) => [w.id, w]));
      const now = new Date().toISOString();
      const windows = snapshot.windows.map((w) => {
        if (w.status !== 'tampered' && w.status !== 'missing') return w;
        const before = previous.get(w.id);
        const seenBefore = before && before.status === w.status ? before.detectedAt : undefined;
        return { ...w, detectedAt: w.detectedAt ?? seenBefore ?? now };
      });
      set({
        windows,
        windowSeconds: snapshot.windowSeconds,
        chain: snapshot.chain,
        generatedAt: snapshot.generatedAt,
        emptyReason: snapshot.emptyReason,
      });
    },

    fetchWindows: async () => {
      set({ loading: true, error: null });
      try {
        const snapshot = await get().repository.getSnapshot();
        get().applySnapshot(snapshot);
        set({ loading: false, hasLoaded: true });
      } catch (err) {
        set({ error: describeError(err, 'Failed to load windows'), loading: false, hasLoaded: true });
      }
    },

    triggerModification: async (kind) => {
      const { isModifying, isScanning, villainPlayed, repository } = get();
      if (isModifying || isScanning) return;
      if (kind === 'delete' && !repository.simulateDeletion) {
        set(toast('Deletion simulation exists only for demo data; the live vault never deletes from the browser.', 'warning'));
        return;
      }
      if (!requireRole('operator', 'run attack simulations')) return;

      if (!villainPlayed) {
        // First run: the cinematic plays, and AttackOverlay calls runSimulation when it ends.
        setStoredVillainPlayed(true);
        get().addEvent('Intrusion alert: unauthorized modifier connected', 'warning');
        set({
          isModifying: true,
          villainPlayed: true,
          attackKind: kind,
          isAttackOverlayOpen: true,
          glitchActive: true,
        });
        setTimeout(() => set({ glitchActive: false }), 400);
        return;
      }
      set({ isModifying: true });
      await get().runSimulation(kind);
    },

    runSimulation: async (kind) => {
      const state = get();
      const { repository, addEvent } = state;
      const target = kind === 'tamper' ? selectSimulationTarget(state) : selectDeletionTarget(state);
      set({ isModifying: true, glitchActive: true, cardGlitchId: target ?? null, attackKind: kind });

      try {
        let affectedId: number;
        let message: string;
        if (kind === 'tamper') {
          const result = await repository.simulateAttack(target ?? undefined);
          affectedId = result.windowId;
          const line = result.lineIndex === null ? 'one log line' : `log line ${result.lineIndex}`;
          message = `Window ${affectedId} tampered: ${line} changed. Status re-read from ${
            repository.mode === 'live' ? 'the server' : 'demo data'
          }.`;
        } else {
          if (!repository.simulateDeletion || typeof target !== 'number') {
            throw new Error('No anchored window is available to remove');
          }
          await repository.simulateDeletion(target);
          affectedId = target;
          message = `Window ${affectedId} local record removed (demo data). It now shows as missing.`;
        }

        await get().fetchWindows();
        // fetchWindows never throws; a failed re-read only shows up in `error`.
        const rereadError = get().error;
        if (rereadError) {
          message =
            `Attack sent: window ${affectedId} was changed on the server, but its status could ` +
            `not be re-read (${rereadError}). The grid may be out of date: press Retry.`;
        }
        // A successful simulated attack is still shown as an alarm (the point of the demo).
        const type: ToastType = rereadError ? 'warning' : kind === 'tamper' ? 'error' : 'warning';
        set({ selectedId: affectedId, cardGlitchId: affectedId, ...toast(message, type) });
        addEvent(message, type);
        scrollToWindow(affectedId);
        void get().fetchThreats();
      } catch (err) {
        let msg = describeError(err, 'Simulation failed');
        if (err instanceof ApiError && err.status === 404) {
          msg = 'Attack simulation is disabled on this backend (it needs SENTINEL_DEMO_MODE=1).';
        }
        set(toast(msg, 'error'));
        addEvent(`Simulation failed: ${msg}`, 'error');
      } finally {
        set({ isModifying: false });
        setTimeout(() => set({ glitchActive: false, cardGlitchId: null }), 400);
      }
    },

    startVerification: async () => {
      const { isScanning, isModifying, addEvent, scanStepMs } = get();
      if (isScanning || isModifying) return;

      const ids = [...get().windows].sort((a, b) => a.id - b.id).map((w) => w.id);
      set({ isScanning: true, scanningIndex: ids[0] ?? null });
      addEvent('Verification started: re-reading window status', 'info');

      // Purely visual sweep, capped at about 2 s however many windows there are.
      const step = ids.length > 0 ? Math.min(scanStepMs, 2000 / ids.length) : 0;
      for (const id of ids) {
        set({ scanningIndex: id });
        if (step > 0) await new Promise((resolve) => setTimeout(resolve, step));
      }

      try {
        await get().fetchWindows();
        const { windows, error } = get();
        if (error) {
          set(toast(`Verification failed: ${error}`, 'error'));
          return;
        }
        const count = (s: WindowStatus) => windows.filter((w) => w.status === s).length;
        windows.forEach((w) => {
          if (w.status === 'tampered') addEvent(`Window ${w.id} hash mismatch: ${w.reason ?? ''}`, 'error');
          else if (w.status === 'missing') addEvent(`Window ${w.id} record missing: ${w.reason ?? ''}`, 'warning');
        });
        const summary =
          `Scan complete: ${count('tampered')} tampered, ${count('missing')} missing, ` +
          `${count('intact')} intact, ${count('pending_anchor')} pending anchor`;
        const type: ToastType = count('tampered') + count('missing') > 0 ? 'warning' : 'success';
        addEvent(summary, type);
        set(toast(summary, type));
      } finally {
        set({ isScanning: false, scanningIndex: null });
      }
    },

    askResetDemo: async () => {
      const { repository, isModifying, isScanning } = get();
      if (isModifying || isScanning) return;
      if (repository.mode === 'demo') {
        await get().resetDemo();
        return;
      }
      // Check the role first so nobody confirms a request the backend will refuse.
      if (!requireRole('operator', 'request a reset')) return;
      set({ isResetConfirmOpen: true });
    },

    resetDemo: async () => {
      const { repository, addEvent, isModifying, isScanning } = get();
      if (isModifying || isScanning) return;
      if (!requireRole('operator', 'request a reset')) return;
      try {
        const result = await repository.resetDemo();
        if (result.kind === 'approval_requested') {
          const msg =
            `Reset requested (approval ${result.approval.approval_id}). ` +
            'A different admin must approve it in the Approvals panel.';
          addEvent(msg, 'info');
          set(toast(msg, 'info'));
          await get().fetchApprovals();
          return;
        }
        set({ windows: [] }); // demo reset: forget "first seen" times too
        get().applySnapshot(result.snapshot);
        addEvent('Demo data reset: all sample windows restored', 'info');
        set({ ...CLEARED_UI, toastMessage: null });
        void get().fetchThreats();
      } catch (err) {
        const msg = describeError(err, 'Reset failed');
        addEvent(`Reset failed: ${msg}`, 'error');
        set(toast(msg, 'error'));
      }
    },

    fullReset: async () => {
      setStoredVillainPlayed(false);
      set({ ...CLEARED_UI, villainPlayed: false });
      if (get().repository.mode === 'demo') {
        const result = await get().repository.resetDemo();
        if (result.kind === 'reset') {
          set({ windows: [] });
          get().applySnapshot(result.snapshot);
        }
      }
      get().addEvent('Full reset: cinematic sequence re-enabled', 'info');
      set(toast('Full reset complete. Attack cinematic re-enabled.', 'success'));
    },

    cloudSync: async () => {
      const { isSyncing, isBackendConnected, addEvent } = get();
      if (!isBackendConnected) {
        set(toast('Backend offline: cloud sync unavailable', 'warning'));
        return;
      }
      if (isSyncing) return;
      if (!requireRole('operator', 'run a cloud sync')) return;
      set({ isSyncing: true });
      addEvent('Cloud sync started', 'info');
      try {
        const r = await triggerCloudSync();
        const msg = `Cloud sync: ${r.synced} uploaded, ${r.skipped} skipped, ${r.failed} failed`;
        const type: ToastType = r.failed > 0 ? 'warning' : 'success';
        addEvent(msg, type);
        set(toast(r.message || msg, type));
      } catch (err) {
        const msg = describeError(err, 'Cloud sync failed');
        addEvent(msg, 'error');
        set(toast(msg, 'error'));
      } finally {
        set({ isSyncing: false });
      }
    },

    fetchThreats: async () => {
      const { repository, session } = get();
      if (repository.mode === 'live' && !session) {
        set({ threats: null, threatsError: 'Sign in to view threat detections.', threatsLoading: false });
        return;
      }
      set({ threatsLoading: true });
      try {
        const threats = await repository.getThreats();
        threats.scores.sort((a, b) => b.score - a.score);
        set({ threats, threatsError: null, threatsLoading: false });
      } catch (err) {
        set({ threats: null, threatsError: describeError(err, 'Detections unavailable'), threatsLoading: false });
      }
    },

    fetchApprovals: async () => {
      const { repository, session } = get();
      if (repository.mode !== 'live' || !session) {
        set({ approvals: [], approvalsError: null, approvalsLoading: false });
        return;
      }
      set({ approvalsLoading: true });
      try {
        const res = await fetchPendingApprovals();
        set({ approvals: res.pending ?? [], approvalsError: null, approvalsLoading: false });
      } catch (err) {
        set({ approvalsError: describeError(err, 'Approvals unavailable'), approvalsLoading: false });
      }
    },

    approve: async (approvalId) => {
      const { addEvent } = get();
      if (!requireRole('admin', 'approve requests')) return;
      try {
        const res = await approveAction(approvalId);
        const msg = `Approved ${res.approval.action} (${approvalId}); the backend executed it.`;
        addEvent(msg, 'success');
        set(toast(msg, 'success'));
        if (res.approval.action === 'reset_demo') {
          set({ ...CLEARED_UI, windows: [] });
          await get().fetchWindows();
        }
      } catch (err) {
        const msg = describeError(err, 'Approval failed');
        addEvent(`Approval failed: ${msg}`, 'error');
        set(toast(msg, 'error'));
      }
      await get().fetchApprovals();
    },

    reject: async (approvalId, reason) => {
      const { addEvent } = get();
      if (!requireRole('admin', 'reject requests')) return;
      try {
        const res = await rejectAction(approvalId, reason);
        const msg = `Rejected ${res.approval.action} (${approvalId}).`;
        addEvent(msg, 'success');
        set(toast(msg, 'success'));
      } catch (err) {
        const msg = describeError(err, 'Reject failed');
        addEvent(`Reject failed: ${msg}`, 'error');
        set(toast(msg, 'error'));
      }
      await get().fetchApprovals();
    },

    signIn: async (apiKey) => {
      const key = apiKey.trim();
      if (!key) throw new Error('Enter an API key');
      let res: Awaited<ReturnType<typeof fetchSession>>;
      try {
        res = await fetchSession(key);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) throw new Error('That API key was not accepted.');
        throw new Error(describeError(err, 'Sign-in failed'));
      }
      if (!res.principal || !isRole(res.role)) throw new Error('Unexpected /api/session response');
      storeApiKey(key);
      const msg = `Signed in as ${res.principal} (${res.role})`;
      set({ session: { principal: res.principal, role: res.role }, isSignInOpen: false, ...toast(msg, 'success') });
      get().addEvent(msg, 'success');
      await Promise.all([get().fetchThreats(), get().fetchApprovals()]);
    },

    signOut: () => {
      clearStoredApiKey();
      const who = get().session?.principal;
      set({ session: null, approvals: [], approvalsError: null });
      if (who) get().addEvent(`Signed out (${who})`, 'info');
      void get().fetchThreats();
    },

    restoreSession: async () => {
      if (!getStoredApiKey()) return;
      try {
        const res = await fetchSession();
        if (res.principal && isRole(res.role)) {
          set({ session: { principal: res.principal, role: res.role } });
          return;
        }
      } catch (err) {
        if (!(err instanceof ApiError) || (err.status !== 401 && err.status !== 403)) return;
      }
      clearStoredApiKey(); // the stored key is no longer valid
      set({ session: null });
    },

    initBackendConnection: async () => {
      const { addEvent } = get();
      let snapshot: VaultSnapshot | null = null;
      let statusError: string | null = null;
      try {
        snapshot = await apiLogRepository.getSnapshot();
      } catch (err) {
        if (isBackendUnreachable(err)) {
          set({ repository: defaultLogRepository, dataMode: 'demo', isBackendConnected: false });
          addEvent(`Backend unreachable (${describeError(err)}): showing DEMO data`, 'warning');
          await get().fetchWindows();
          await get().fetchThreats();
          return;
        }
        // The backend answered, but with an error (500, 401, unknown status...).
        // Fail closed: stay live and show the error, never swap in demo windows.
        statusError = describeError(err, 'Failed to load windows');
      }

      set({
        repository: apiLogRepository,
        dataMode: 'live',
        isBackendConnected: true,
        windows: [],
        chain: OFFLINE_CHAIN,
        generatedAt: null,
        emptyReason: null,
        loading: false,
        hasLoaded: true,
        error: statusError,
      });
      if (snapshot) {
        get().applySnapshot(snapshot);
        addEvent(
          `Live backend connected: ${snapshot.windows.length} window(s), chain ${
            snapshot.chain.connected ? `connected (id ${snapshot.chain.chainId ?? '?'})` : 'offline'
          }`,
          'success',
        );
      } else {
        addEvent(`Backend answered but window status failed: ${statusError}`, 'error');
      }

      try {
        const llm = await fetchLlmStatus();
        set({ llmAvailable: Boolean(llm.available), llmModel: llm.model ?? null });
      } catch {
        set({ llmAvailable: false, llmModel: null });
      }

      await get().restoreSession();
      await Promise.all([get().fetchThreats(), get().fetchApprovals()]);
    },
  };
});

// ─── Selectors ─────────────────────────────────────────────────────────────────

export const selectCount = (status: WindowStatus) => (state: VaultState): number =>
  state.windows.filter((w) => w.status === status).length;

export const selectIntactCount = selectCount('intact');
export const selectTamperedCount = selectCount('tampered');
export const selectMissingCount = selectCount('missing');
export const selectPendingCount = selectCount('pending_anchor');

/**
 * Which window "Simulate attack" targets: the selected window if it can still
 * be tampered, otherwise undefined so the backend picks the newest INTACT one.
 */
export function selectSimulationTarget(state: Pick<VaultState, 'windows' | 'selectedId'>): number | undefined {
  const selected = state.windows.find((w) => w.id === state.selectedId);
  if (selected && (selected.status === 'intact' || selected.status === 'pending_anchor')) {
    return selected.id;
  }
  return undefined;
}

/** Demo deletion target: the selected anchored window, else the newest intact anchored one. */
export function selectDeletionTarget(state: Pick<VaultState, 'windows' | 'selectedId'>): number | null {
  const canRemove = (w: LogWindow) => w.anchored && w.status !== 'missing';
  const selected = state.windows.find((w) => w.id === state.selectedId);
  if (selected && canRemove(selected)) return selected.id;
  const candidates = state.windows.filter((w) => canRemove(w) && w.status === 'intact');
  return candidates.length ? candidates[candidates.length - 1].id : null;
}

export const selectFilteredWindows = (state: VaultState): LogWindow[] => {
  const { windows, statusFilter, windowSearchQuery } = state;
  let result = statusFilter === 'all' ? [...windows] : windows.filter((w) => w.status === statusFilter);

  const query = windowSearchQuery.trim().toLowerCase();
  if (query) {
    result = result.filter((w) => {
      const idMatch = w.id.toString() === query || `window ${w.id}`.includes(query) || `#${w.id}` === query;
      const hashes = [w.sealedHash, w.recomputedHash, w.anchoredHash, currentHash(w)];
      const hashMatch = hashes.some((h) => h?.toLowerCase().includes(query));
      const statusMatch = STATUS_LABEL[w.status].toLowerCase().includes(query);
      const timeMatch = `${w.start ?? ''} ${w.end ?? ''}`.toLowerCase().includes(query);
      return idMatch || hashMatch || statusMatch || timeMatch;
    });
  }
  return result.sort((a, b) => a.id - b.id);
};

/**
 * An UNSIGNED JSON export of what the dashboard currently shows. It is a
 * convenience for reports; the evidence is the hash chain and the on-chain
 * anchors, which anyone can re-verify.
 */
export const generateAuditManifest = (state: VaultState) => {
  const tampered = selectTamperedCount(state);
  const missing = selectMissingCount(state);
  return {
    vault: 'Sentinel Vault — Tamper-Evident Security Log Vault',
    format: 'sentinel-dashboard-export/1',
    signed: false,
    note: 'Unsigned dashboard export. Re-verify hashes against hash_chain.json and the on-chain anchors.',
    exportedAt: new Date().toISOString(),
    source: state.dataMode === 'live' ? 'live backend (/api/status)' : 'demo data',
    backendGeneratedAt: state.generatedAt,
    windowSeconds: state.windowSeconds,
    chain: state.chain,
    summary: {
      total: state.windows.length,
      intact: selectIntactCount(state),
      tampered,
      missing,
      pendingAnchor: selectPendingCount(state),
      verificationStatus: tampered > 0 || missing > 0 ? 'INTEGRITY_COMPROMISED' : 'NO_PROBLEMS_FOUND',
    },
    windows: state.windows.map((w) => ({
      windowId: w.id,
      startUtc: w.start,
      endUtc: w.end,
      status: w.status,
      reason: w.reason,
      numLines: w.numLines,
      hashVersion: w.hashVersion,
      sealedHash: w.sealedHash,
      recomputedHash: w.recomputedHash,
      anchoredHash: w.anchoredHash,
      anchored: w.anchored,
      merkleBatchId: w.batchId,
      firstSeenByDashboardUtc: w.detectedAt ?? null,
    })),
    recentEvents: state.events.slice(0, 20),
  };
};
