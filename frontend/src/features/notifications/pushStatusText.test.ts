import { describe, expect, it } from 'vitest';
import { describeFcmStatus, describeRiskAlerts } from './pushStatusText';
import type { ApiRiskAlertsResponse } from '@/services/apiClient';

const risk = (overrides: Partial<ApiRiskAlertsResponse>): ApiRiskAlertsResponse => ({
  success: true,
  high_risk_users: 1,
  detections: 0,
  alerted: [{ key: 'risk:bob', summary: 'High-risk user bob (score 80)' }],
  sent: 0,
  duplicates: 0,
  rate_limited: 0,
  fcm_available: true,
  ...overrides,
});

describe('describeFcmStatus', () => {
  it('says whether push is configured and how many devices are registered', () => {
    expect(describeFcmStatus({ success: true, fcm_available: true, registered_devices: 1 })).toBe(
      'Configured on the server · 1 registered device',
    );
    expect(describeFcmStatus({ success: true, fcm_available: false, registered_devices: 0 })).toMatch(
      /^Not configured on the server .* 0 registered devices$/,
    );
  });
});

describe('describeRiskAlerts', () => {
  it('counts as delivered only when sent > 0', () => {
    expect(describeRiskAlerts(risk({ sent: 1 }))).toEqual({
      text: 'Risk summary (1 risk) pushed to 1 device(s).',
      delivered: true,
    });
  });

  it('explains every way that nothing was sent', () => {
    const cases: [Partial<ApiRiskAlertsResponse>, RegExp][] = [
      [{ high_risk_users: 0, detections: 0, alerted: [] }, /nothing to send/],
      [{ alerted: [], rate_limited: 1 }, /Rate limited/],
      [{ alerted: [], duplicates: 2 }, /already alerted/],
      [{ fcm_available: false }, /not configured on the server/],
      [{}, /no registered device received/],
    ];
    for (const [overrides, expected] of cases) {
      const result = describeRiskAlerts(risk(overrides));
      expect(result.delivered).toBe(false);
      expect(result.text).toMatch(expected);
    }
  });
});
