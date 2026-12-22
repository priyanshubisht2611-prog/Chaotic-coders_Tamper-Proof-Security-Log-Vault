/**
 * Front-end view of one sealed log window.
 *
 * The statuses mirror GET /api/status in docs/API.md (lower-cased):
 *  - intact          recomputed hash equals the on-chain anchor (never without an anchor)
 *  - tampered        recomputed hash differs from the anchor or local seal (or seal differs from anchor)
 *  - missing         anchored on-chain, but the local record or its log lines are gone
 *  - pending_anchor  matches its local seal but is not anchored on-chain yet
 */
export type WindowStatus = 'intact' | 'tampered' | 'missing' | 'pending_anchor';

export const WINDOW_STATUSES: readonly WindowStatus[] = [
  'intact',
  'tampered',
  'missing',
  'pending_anchor',
];

/** Short human label for a status, e.g. for badges. */
export const STATUS_LABEL: Record<WindowStatus, string> = {
  intact: 'Intact',
  tampered: 'Tampered',
  missing: 'Missing',
  pending_anchor: 'Pending anchor',
};

export interface LogWindow {
  id: number;
  /** ISO time the window starts: backend `window_start` (the previous seal), else
   * end - window_seconds. Null if the backend has no record. */
  start: string | null;
  /** ISO time the window ends: when it was sealed (backend `window_end` / `timestamp`). */
  end: string | null;
  status: WindowStatus;
  /** Backend explanation of the status, e.g. "Matches the on-chain anchor". */
  reason: string | null;
  numLines: number;
  hashVersion: number | null;
  /** Hash written to hash_chain.json when the window was sealed. */
  sealedHash: string | null;
  /** Hash recomputed from the log lines as they are now. */
  recomputedHash: string | null;
  /** Hash stored in the on-chain Merkle batch, if anchored. */
  anchoredHash: string | null;
  anchored: boolean;
  batchId: number | null;
  /** Set by the UI the first time it saw this window in a non-intact state. */
  detectedAt?: string;
}

/** On-chain connection state reported by /api/status. */
export interface ChainState {
  connected: boolean;
  chainId: number | null;
  address: string | null;
  reason: string | null;
}

/** Everything one /api/status call (or the demo repository) tells the UI. */
export interface VaultSnapshot {
  windows: LogWindow[];
  /** Length of one window in seconds, from the backend. Null if unknown. */
  windowSeconds: number | null;
  chain: ChainState;
  generatedAt: string | null;
  /** Backend hint shown when there are no windows yet. */
  emptyReason: string | null;
}

/** The hash a person most likely wants to look at: what the logs hash to now. */
export const currentHash = (w: LogWindow): string | null =>
  w.recomputedHash ?? w.sealedHash ?? w.anchoredHash;

/** The hash the current one is checked against (anchor first, as the backend does). */
export const referenceHash = (w: LogWindow): string | null => w.anchoredHash ?? w.sealedHash;
