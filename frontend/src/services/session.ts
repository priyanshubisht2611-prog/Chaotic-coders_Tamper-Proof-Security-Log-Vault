/**
 * session.ts — where the operator's API key lives in the browser.
 *
 * Why sessionStorage: the key must never be compiled into the bundle (anyone
 * could read it), and it should disappear when the tab is closed. The key is
 * only ever sent in the X-API-Key header (docs/API.md), never in a URL.
 */

export type Role = 'viewer' | 'operator' | 'admin';

export interface Session {
  principal: string;
  role: Role;
}

const STORAGE_KEY = 'sentinel_api_key';
const ROLE_ORDER: Role[] = ['viewer', 'operator', 'admin'];

export function getStoredApiKey(): string | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage.getItem(STORAGE_KEY);
  } catch {
    return null; // storage blocked (private mode, sandboxed iframe)
  }
}

export function storeApiKey(key: string): void {
  try {
    sessionStorage.setItem(STORAGE_KEY, key);
  } catch {
    // Without storage the key only lives until the page reloads; that is acceptable.
  }
}

export function clearStoredApiKey(): void {
  try {
    sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // nothing to clear
  }
}

/** True when `session` has at least `needed` (roles are ordered viewer < operator < admin). */
export function hasRole(session: Session | null, needed: Role): boolean {
  if (!session) return false;
  return ROLE_ORDER.indexOf(session.role) >= ROLE_ORDER.indexOf(needed);
}

export function isRole(value: unknown): value is Role {
  return typeof value === 'string' && (ROLE_ORDER as string[]).includes(value);
}
