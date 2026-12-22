/**
 * Demo data, used only when the Flask backend is unreachable.
 *
 * The UI labels this as demo data. The hashes are a real v2 hash chain:
 * frontend/scripts/generate_mock_chain.py computes them with
 * backend/vault_hash.window_hash over made-up log lines, so each window's hash
 * depends on the previous one, as in the real vault.
 */
import { LogWindow, VaultSnapshot } from '@/types/log';
import type { ThreatReport } from '@/services/logRepository';

export const DEMO_WINDOW_SECONDS = 3600;
const DEMO_DAY_START = Date.parse('2026-12-22T00:00:00Z');

const DEMO_CHAIN: ReadonlyArray<{ id: number; numLines: number; hash: string }> = [
  { id: 0, numLines: 4, hash: '09d6479dc86eaa29f875a03961c8fd60350f6f94c2cbf12fd420f5dbdd03973c' },
  { id: 1, numLines: 4, hash: 'e6ebb021be12cc472f6b58c5181e05d5968b114886e25343dab215754a4a822e' },
  { id: 2, numLines: 4, hash: '7af7958e2c987e3a33fbeac010a2687657a2ae2b7ff9b2e1647cbc62f031eb66' },
  { id: 3, numLines: 4, hash: 'f2e8c07597a721842991edde38afd1601df2b2d1eb63adf2229910142780e1db' },
  { id: 4, numLines: 4, hash: 'f279947fda2010c63d4fbfa5457579071c2f8cf3a6e7ebed0c50fde75365448f' },
  { id: 5, numLines: 4, hash: 'cb96453a9028ef2d1d1a72410d31d3715c237e3987f35b83a0d2f2c935a8b340' },
  { id: 6, numLines: 4, hash: '4b266e3ef320982385f45df1dc0c6c73a8783548b46bb01797f283862230f73a' },
  { id: 7, numLines: 4, hash: 'cf91ac9461fadc598f45004050b8c212036c221ccd390dc8fea37b51e78a6613' },
  { id: 8, numLines: 4, hash: '01d583d86badf9c91496598dc13e0d8117c9b6168d9ca1df901a41baa62849ff' },
  { id: 9, numLines: 4, hash: 'd8a1f8ee8f5037a022e988f2f5195b5e04008cbfc331730fdef81f6ca427d111' },
  { id: 10, numLines: 4, hash: '49dd371e36f33f522e1008859a8619b5cf742e874b2bc1512ede9d7d13034ce1' },
  { id: 11, numLines: 4, hash: '9eb46c70d1ace1a1d6daccdcd12f19963f5235a30c7a7952b01c4b2fe3f60e25' },
];

/** Windows 0-7 sit in Merkle batch 0, 8-9 in batch 1; 10-11 are not anchored yet. */
const demoBatch = (id: number): number | null => (id <= 7 ? 0 : id <= 9 ? 1 : null);

export const INITIAL_MOCK_LOGS: readonly LogWindow[] = DEMO_CHAIN.map(({ id, numLines, hash }) => {
  const batchId = demoBatch(id);
  const anchored = batchId !== null;
  const startMs = DEMO_DAY_START + id * DEMO_WINDOW_SECONDS * 1000;
  return {
    id,
    start: new Date(startMs).toISOString(),
    end: new Date(startMs + DEMO_WINDOW_SECONDS * 1000).toISOString(),
    status: anchored ? 'intact' : 'pending_anchor',
    reason: anchored ? 'Matches the on-chain anchor' : 'Matches its local seal; not anchored yet',
    numLines,
    hashVersion: 2,
    sealedHash: hash,
    recomputedHash: hash,
    anchoredHash: anchored ? hash : null,
    anchored,
    batchId,
  };
});

export const DEMO_SNAPSHOT_META: Omit<VaultSnapshot, 'windows' | 'emptyReason'> = {
  windowSeconds: DEMO_WINDOW_SECONDS,
  chain: { connected: true, chainId: 31337, address: null, reason: 'Simulated chain (demo data)' },
  generatedAt: null,
};

/** Sample detections so the panel is not empty offline. Clearly labelled as demo data in the UI. */
export const DEMO_THREATS: ThreatReport = {
  scores: [
    { user: 'mallory', score: 72, level: 'HIGH', reasons: ['9 AUTH_FAILURE', 'off-hours'] },
    { user: 'eva', score: 35, level: 'MEDIUM', reasons: ['3 AUTH_FAILURE'] },
    { user: 'alice', score: 10, level: 'LOW', reasons: ['normal activity'] },
  ],
  alerts: [
    {
      type: 'BRUTE_FORCE',
      source_ip: '203.0.113.7',
      user: 'mallory',
      count: 9,
      window_start: '2026-12-22T03:00:00Z',
      window_end: '2026-12-22T03:05:00Z',
      detail: '9 failed logins for one user from one IP (demo data)',
    },
  ],
};
