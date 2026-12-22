/**
 * mockLogRepository.ts — in-browser demo data for offline presentations.
 *
 * It follows the same rules as the backend (docs/API.md) so the demo teaches
 * the real behaviour: an attack changes the recomputed hash of one window,
 * and "missing" only exists for windows that were anchored on-chain.
 */
import { LogWindow, VaultSnapshot } from '@/types/log';
import { AttackResult, LogRepository, ResetResult, ThreatReport } from './logRepository';
import { DEMO_SNAPSHOT_META, DEMO_THREATS, INITIAL_MOCK_LOGS } from '@/data/mockLogs';

export interface MockRepositoryOptions {
  /** Fake network latency in ms. Tests pass 0 so they stay fast and deterministic. */
  delayMs?: number;
}

/** Stand-in for "the log lines changed": a different, but stable, hex string. */
export const tamperedHashOf = (hash: string): string => hash.split('').reverse().join('');

export class MockLogRepository implements LogRepository {
  readonly mode = 'demo' as const;
  private windows: LogWindow[];
  private readonly delayMs: number;

  constructor(
    private readonly initialLogs: readonly LogWindow[] = INITIAL_MOCK_LOGS,
    options: MockRepositoryOptions = {},
  ) {
    this.delayMs = options.delayMs ?? 300;
    this.windows = initialLogs.map((w) => ({ ...w }));
  }

  private async delay(): Promise<void> {
    if (this.delayMs <= 0) return;
    await new Promise((resolve) => setTimeout(resolve, this.delayMs));
  }

  private snapshot(): VaultSnapshot {
    return {
      ...DEMO_SNAPSHOT_META,
      windows: this.windows.map((w) => ({ ...w })),
      emptyReason: this.windows.length === 0 ? 'The demo data set is empty.' : null,
    };
  }

  async getSnapshot(): Promise<VaultSnapshot> {
    await this.delay();
    return this.snapshot();
  }

  async simulateAttack(windowId?: number): Promise<AttackResult> {
    await this.delay();
    const target =
      windowId === undefined
        ? [...this.windows].reverse().find((w) => w.status === 'intact')
        : this.windows.find((w) => w.id === windowId);
    if (!target) {
      throw new Error(windowId === undefined ? 'No intact window left to tamper' : `Window ${windowId} not found`);
    }
    if (!target.recomputedHash) {
      throw new Error(`Window ${target.id} has no log lines to change`);
    }
    const index = this.windows.indexOf(target);
    this.windows[index] = {
      ...target,
      status: 'tampered',
      recomputedHash: tamperedHashOf(target.recomputedHash),
      reason: target.anchored
        ? 'Recomputed hash differs from the on-chain anchor'
        : 'Recomputed hash differs from the local seal',
    };
    return { windowId: target.id, lineIndex: 0 };
  }

  async simulateDeletion(windowId: number): Promise<void> {
    await this.delay();
    const index = this.windows.findIndex((w) => w.id === windowId);
    if (index === -1) throw new Error(`Window ${windowId} not found`);
    const target = this.windows[index];
    if (!target.anchored) {
      // Without an anchor there is no independent record that the window existed.
      throw new Error(`Window ${windowId} is not anchored on-chain, so its loss could not be detected`);
    }
    this.windows[index] = {
      ...target,
      status: 'missing',
      sealedHash: null,
      recomputedHash: null,
      numLines: 0,
      reason: 'Anchored on-chain, but the local record is gone',
    };
  }

  async resetDemo(): Promise<ResetResult> {
    await this.delay();
    this.windows = this.initialLogs.map((w) => ({ ...w }));
    return { kind: 'reset', snapshot: this.snapshot() };
  }

  async getThreats(): Promise<ThreatReport> {
    await this.delay();
    return {
      scores: DEMO_THREATS.scores.map((s) => ({ ...s })),
      alerts: DEMO_THREATS.alerts.map((a) => ({ ...a })),
    };
  }
}

export const defaultLogRepository = new MockLogRepository();
