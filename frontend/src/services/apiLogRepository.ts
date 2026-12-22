/**
 * apiLogRepository.ts — LogRepository backed by the Flask API (docs/API.md).
 *
 * The server is the only source of truth: after any action the store
 * re-reads /api/status instead of patching windows locally.
 */
import { LogWindow, VaultSnapshot, WindowStatus } from '@/types/log';
import { AttackResult, LogRepository, ResetResult, ThreatReport } from './logRepository';
import {
  ApiStatusResponse,
  ApiWindow,
  ApiWindowStatus,
  fetchStatus,
  fetchUserScores,
  requestAction,
  simulateAttack,
} from './apiClient';

const STATUS_MAP: Record<ApiWindowStatus, WindowStatus> = {
  INTACT: 'intact',
  TAMPERED: 'tampered',
  MISSING: 'missing',
  PENDING_ANCHOR: 'pending_anchor',
};

export function mapStatus(status: ApiWindowStatus): WindowStatus {
  const mapped = STATUS_MAP[status];
  if (!mapped) {
    // Fail loudly rather than showing an unknown state as "intact".
    throw new Error(`Unknown window status from backend: ${String(status)}`);
  }
  return mapped;
}

/** Start of a window = its end - window_seconds; null when either is unknown.
 * Only used when the backend does not send window_start (the first window). */
export function windowStartBefore(end: string | null, windowSeconds: number | null): string | null {
  if (!end || !windowSeconds) return null;
  const ms = Date.parse(end);
  if (Number.isNaN(ms)) return null;
  return new Date(ms - windowSeconds * 1000).toISOString();
}

export function windowFromApi(w: ApiWindow, windowSeconds: number | null): LogWindow {
  // The backend's `timestamp` is the SEAL time, i.e. the end of the window:
  // the lines were appended between window_start (the previous seal) and it.
  const end = w.window_end ?? w.timestamp ?? null;
  return {
    id: w.window_id,
    start: w.window_start ?? windowStartBefore(end, windowSeconds),
    end,
    status: mapStatus(w.status),
    reason: w.reason ?? null,
    numLines: w.num_lines ?? 0,
    hashVersion: w.hash_version ?? null,
    sealedHash: w.sealed_hash ?? null,
    recomputedHash: w.recomputed_hash ?? null,
    anchoredHash: w.anchored_hash ?? null,
    anchored: Boolean(w.anchored),
    batchId: w.batch_id ?? null,
  };
}

export function snapshotFromApi(data: ApiStatusResponse): VaultSnapshot {
  const windowSeconds = data.window_seconds ?? null;
  const chain = data.chain ?? { connected: false, chain_id: null, address: null, reason: null };
  const windows = (data.windows ?? []).map((w) => windowFromApi(w, windowSeconds));
  return {
    windows,
    windowSeconds,
    chain: {
      connected: Boolean(chain.connected),
      chainId: chain.chain_id ?? null,
      address: chain.address ?? null,
      reason: chain.reason ?? null,
    },
    generatedAt: data.generated_at ?? null,
    emptyReason:
      windows.length === 0
        ? (data.warning ?? null) ||
          'The backend has not sealed any log windows yet. Start the log generator and ' +
            'wait for the first window to close (window length: ' +
            (windowSeconds ? `${windowSeconds} s` : 'unknown') +
            ').'
        : null,
  };
}

export class ApiLogRepository implements LogRepository {
  readonly mode = 'live' as const;

  async getSnapshot(): Promise<VaultSnapshot> {
    return snapshotFromApi(await fetchStatus());
  }

  async simulateAttack(windowId?: number): Promise<AttackResult> {
    const res = await simulateAttack(windowId);
    return { windowId: res.window_id, lineIndex: res.line_index ?? null };
  }

  /** Live reset is never immediate: it becomes a dual-custody request. */
  async resetDemo(): Promise<ResetResult> {
    const res = await requestAction('reset_demo', { reason: 'Reset requested from dashboard' });
    return { kind: 'approval_requested', approval: res.approval };
  }

  async getThreats(): Promise<ThreatReport> {
    const res = await fetchUserScores();
    return { scores: res.scores ?? [], alerts: res.alerts ?? [] };
  }
}

export const apiLogRepository = new ApiLogRepository();
