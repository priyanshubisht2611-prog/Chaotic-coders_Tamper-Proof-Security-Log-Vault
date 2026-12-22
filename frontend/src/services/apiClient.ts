/**
 * apiClient.ts — typed HTTP client for the Sentinel Vault Flask backend.
 *
 * Every request goes through `request()` so that:
 *  - the signed-in operator's key is sent as X-API-Key (never in the URL),
 *  - HTTP errors and `{"success": false}` bodies both become an ApiError
 *    with the backend's own message, so the UI never reports a false success.
 *
 * Response shapes follow docs/API.md. In development Vite proxies /api/* to
 * Flask on http://127.0.0.1:5000; in production Flask serves this bundle.
 */
import { getStoredApiKey, Role } from './session';

// ─── Response types (docs/API.md) ──────────────────────────────────────────────

export type ApiWindowStatus = 'INTACT' | 'TAMPERED' | 'MISSING' | 'PENDING_ANCHOR';

export interface ApiWindow {
  window_id: number;
  status: ApiWindowStatus;
  reason: string | null;
  timestamp: string | null;
  num_lines: number;
  hash_version: number | null;
  sealed_hash: string | null;
  recomputed_hash: string | null;
  anchored_hash: string | null;
  anchored: boolean;
  batch_id: number | null;
}

export interface ApiChain {
  connected: boolean;
  chain_id: number | null;
  address: string | null;
  reason: string | null;
}

export interface ApiStatusResponse {
  success: boolean;
  generated_at: string | null;
  window_seconds: number | null;
  chain: ApiChain;
  summary: {
    total: number;
    intact: number;
    tampered: number;
    missing: number;
    pending_anchor: number;
  };
  windows: ApiWindow[];
  /** Not in docs/API.md: some backends explain an empty list here. Shown if present. */
  warning?: string | null;
}

export interface ApiSessionResponse {
  success: boolean;
  principal: string;
  role: Role;
}

export interface ApiLlmStatusResponse {
  available: boolean;
  model: string | null;
}

export interface ApiSimulateAttackResponse {
  success: boolean;
  window_id: number;
  line_index: number;
}

export type ApprovalAction = 'reset_demo' | 'purge_archive' | 'rotate_keys';
export type ApprovalStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'EXPIRED';

export interface Approval {
  approval_id: string;
  action: ApprovalAction;
  details: Record<string, unknown>;
  requested_by: string;
  requested_at: string;
  expires_at: string;
  status: ApprovalStatus;
  decided_by: string | null;
  decided_at: string | null;
}

export interface ApiApprovalResponse {
  success: boolean;
  approval: Approval;
  result?: Record<string, unknown>;
}

export interface ApiAuditEntry {
  seq: number;
  timestamp: string;
  actor: string;
  role: string;
  action: string;
  details: Record<string, unknown>;
  source_ip: string | null;
  prev_hash: string;
  entry_hash: string;
}

export interface ApiAuditVerifyResponse {
  success: boolean;
  intact: boolean;
  entries: number;
  first_bad_seq: number | null;
}

export type ThreatLevel = 'LOW' | 'MEDIUM' | 'HIGH';
export type ThreatAlertType = 'BRUTE_FORCE' | 'PASSWORD_SPRAY' | 'CREDENTIAL_STUFFING';

export interface UserScore {
  user: string;
  score: number;
  level: ThreatLevel;
  reasons: string[];
}

export interface ThreatAlert {
  type: ThreatAlertType;
  source_ip: string;
  user: string | null;
  count: number;
  window_start: string;
  window_end: string;
  detail: string;
}

export interface ApiUserScoresResponse {
  success: boolean;
  scores: UserScore[];
  alerts: ThreatAlert[];
}

export interface AiInvestigation {
  window_id: number;
  status: ApiWindowStatus;
  explanation: string;
  source: 'ollama' | 'rule_based';
  model: string | null;
}

export interface ApiCloudSyncResponse {
  success: boolean;
  configured: boolean;
  synced: number;
  skipped: number;
  failed: number;
  message: string;
}

/** /api/register-fcm-token and /api/send-alert are not in docs/API.md; fields are optional. */
export interface FcmResponse {
  success: boolean;
  message?: string;
  sent?: number;
  registered_count?: number;
}

// ─── Errors ────────────────────────────────────────────────────────────────────

/** A failed call. `status` is the HTTP status (0 when the server was unreachable). */
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

// ─── Core request helper ───────────────────────────────────────────────────────

interface RequestOptions {
  method?: 'GET' | 'POST';
  body?: unknown;
  /** Use this key instead of the stored one (used to validate a key before saving it). */
  apiKey?: string;
}

async function readJson(res: Response): Promise<Record<string, unknown> | null> {
  try {
    const data: unknown = await res.json();
    return data !== null && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  } catch {
    return null; // not JSON (e.g. an HTML 404 page from a proxy)
  }
}

function errorMessage(data: Record<string, unknown> | null, fallback: string): string {
  const msg = data?.error ?? data?.message;
  return typeof msg === 'string' && msg.trim() ? msg : fallback;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, apiKey } = options;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const key = apiKey ?? getStoredApiKey();
  if (key) headers['X-API-Key'] = key;

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError('Backend unreachable', 0);
  }

  const data = await readJson(res);
  if (!res.ok) {
    throw new ApiError(errorMessage(data, `${method} ${path} failed (${res.status})`), res.status);
  }
  // A 200 with success:false is still a failure (e.g. a push that was not sent).
  if (data && data.success === false) {
    throw new ApiError(errorMessage(data, `${method} ${path} reported failure`), res.status);
  }
  if (data === null) {
    throw new ApiError(`${method} ${path} returned no JSON`, res.status);
  }
  return data as T;
}

// ─── Endpoints ─────────────────────────────────────────────────────────────────

export const fetchStatus = () => request<ApiStatusResponse>('/api/status');

export const fetchLlmStatus = () => request<ApiLlmStatusResponse>('/api/llm-status');

/** Validate a key (or the stored one) and learn who it belongs to. */
export const fetchSession = (apiKey?: string) =>
  request<ApiSessionResponse>('/api/session', { apiKey });

/** Demo mode only. Omit windowId to let the backend pick the newest INTACT window. */
export const simulateAttack = (windowId?: number) =>
  request<ApiSimulateAttackResponse>('/api/simulate-attack', {
    method: 'POST',
    body: windowId === undefined ? {} : { window_id: windowId },
  });

export const requestAction = (action: ApprovalAction, details: Record<string, unknown> = {}) =>
  request<ApiApprovalResponse>('/api/actions/request', {
    method: 'POST',
    body: { action, details },
  });

export const fetchPendingApprovals = () =>
  request<{ success: boolean; pending: Approval[] }>('/api/actions/pending');

export const approveAction = (approvalId: string) =>
  request<ApiApprovalResponse>('/api/actions/approve', {
    method: 'POST',
    body: { approval_id: approvalId },
  });

export const rejectAction = (approvalId: string, reason: string) =>
  request<ApiApprovalResponse>('/api/actions/reject', {
    method: 'POST',
    body: { approval_id: approvalId, reason },
  });

export const fetchAuditTrail = (limit = 50) =>
  request<{ success: boolean; entries: ApiAuditEntry[] }>(
    `/api/audit?limit=${encodeURIComponent(String(limit))}`,
  );

export const verifyAuditTrail = () => request<ApiAuditVerifyResponse>('/api/audit/verify');

export const fetchUserScores = () => request<ApiUserScoresResponse>('/api/user-scores');

export const fetchAiInvestigation = (windowId: number) =>
  request<AiInvestigation & { success: boolean }>(
    `/api/ai-investigate?window_id=${encodeURIComponent(String(windowId))}`,
  );

export const triggerCloudSync = () =>
  request<ApiCloudSyncResponse>('/api/cloud-sync', { method: 'POST', body: {} });

export const registerFcmToken = (token: string) =>
  request<FcmResponse>('/api/register-fcm-token', { method: 'POST', body: { token } });

/**
 * Ask the backend to push a notification. Resolves only when the backend
 * reports at least one device actually received it.
 */
export async function sendPushAlert(payload: {
  token?: string;
  title: string;
  body: string;
  severity: 'breach' | 'warning' | 'info' | 'test';
}): Promise<FcmResponse> {
  const res = await request<FcmResponse>('/api/send-alert', { method: 'POST', body: payload });
  if (!res.sent || res.sent < 1) {
    throw new ApiError(res.message || 'The backend did not deliver the notification', 200);
  }
  return res;
}
