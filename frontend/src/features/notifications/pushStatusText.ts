/**
 * pushStatusText.ts — plain-language sentences for the push endpoints.
 *
 * Kept separate from the panel so the wording can be tested on its own. The
 * rule is the same as for the test alert: only say "sent" when the backend
 * reports that at least one device received the push.
 */
import type { ApiFcmStatusResponse, ApiRiskAlertsResponse } from '@/services/apiClient';

const devices = (n: number) => `${n} registered device${n === 1 ? '' : 's'}`;

/** One line for GET /api/fcm-status. */
export function describeFcmStatus(status: ApiFcmStatusResponse): string {
  return status.fcm_available
    ? `Configured on the server · ${devices(status.registered_devices)}`
    : `Not configured on the server (no push can be sent) · ${devices(status.registered_devices)}`;
}

/** Outcome of POST /api/risk-alerts, and whether it counts as delivered. */
export function describeRiskAlerts(res: ApiRiskAlertsResponse): { text: string; delivered: boolean } {
  const risks = (n: number) => `${n} risk${n === 1 ? '' : 's'}`;
  const fresh = res.alerted.length;

  if (res.sent > 0) {
    return { text: `Risk summary (${risks(fresh)}) pushed to ${res.sent} device(s).`, delivered: true };
  }
  if (res.high_risk_users === 0 && res.detections === 0) {
    return { text: 'No high-risk users or attack detections: nothing to send.', delivered: false };
  }
  if (res.rate_limited > 0) {
    return { text: `Rate limited: ${risks(res.rate_limited)} not sent. Try again in a minute.`, delivered: false };
  }
  if (fresh === 0) {
    return {
      text: `Nothing new: ${risks(res.duplicates)} already alerted in the last minute.`,
      delivered: false,
    };
  }
  if (!res.fcm_available) {
    return {
      text: `${risks(fresh)} found, but push is not configured on the server: nothing was sent.`,
      delivered: false,
    };
  }
  return { text: `${risks(fresh)} found, but no registered device received the push.`, delivered: false };
}
