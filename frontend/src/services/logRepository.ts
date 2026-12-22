import { VaultSnapshot } from '@/types/log';
import type { Approval, ThreatAlert, UserScore } from './apiClient';

/** What the backend (or the demo) reports after a simulated attack. */
export interface AttackResult {
  windowId: number;
  lineIndex: number | null;
}

/**
 * Reset either happens at once (demo data) or becomes a dual-custody
 * request that a second admin must approve (live backend).
 */
export type ResetResult =
  | { kind: 'reset'; snapshot: VaultSnapshot }
  | { kind: 'approval_requested'; approval: Approval };

export interface ThreatReport {
  scores: UserScore[];
  alerts: ThreatAlert[];
}

/**
 * The store talks to a repository, never to fetch() directly, so the same UI
 * runs against the live Flask backend or against clearly-labelled demo data.
 */
export interface LogRepository {
  /** 'live' = Flask backend, 'demo' = in-browser sample data. */
  readonly mode: 'live' | 'demo';
  getSnapshot(): Promise<VaultSnapshot>;
  /** Change one log line. Omit windowId to target the newest intact window. */
  simulateAttack(windowId?: number): Promise<AttackResult>;
  /**
   * Demo only: pretend a window's local record vanished. The live backend has
   * no delete endpoint on purpose, so ApiLogRepository does not implement it.
   */
  simulateDeletion?(windowId: number): Promise<void>;
  resetDemo(): Promise<ResetResult>;
  getThreats(): Promise<ThreatReport>;
}
