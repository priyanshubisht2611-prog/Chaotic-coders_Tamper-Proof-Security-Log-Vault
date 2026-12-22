import React from 'react';
import { Loader2, RefreshCw, ShieldAlert, ShieldCheck, UserX } from 'lucide-react';
import { useVaultStore } from '@/store/useVaultStore';
import { ThreatAlertType, ThreatLevel } from '@/services/apiClient';
import { formatUtc } from '@/features/timeline/statusStyles';

const ALERT_LABEL: Record<ThreatAlertType, string> = {
  BRUTE_FORCE: 'Brute force',
  PASSWORD_SPRAY: 'Password spray',
  CREDENTIAL_STUFFING: 'Credential stuffing',
};

const LEVEL_CLASS: Record<ThreatLevel, string> = {
  LOW: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  MEDIUM: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  HIGH: 'border-[#e11d2e]/50 bg-[#e11d2e]/15 text-[#ff4d5a]',
};

/**
 * Threat detections from GET /api/user-scores: per-user behaviour scores and
 * sliding-window login-attack alerts. Every number shown comes from the
 * repository (backend, or labelled demo data); nothing is invented here.
 */
export const ThreatScoringAlert: React.FC = () => {
  const threats = useVaultStore((s) => s.threats);
  const threatsError = useVaultStore((s) => s.threatsError);
  const threatsLoading = useVaultStore((s) => s.threatsLoading);
  const fetchThreats = useVaultStore((s) => s.fetchThreats);
  const dataMode = useVaultStore((s) => s.dataMode);
  const session = useVaultStore((s) => s.session);
  const setSignInOpen = useVaultStore((s) => s.setSignInOpen);

  const alerts = threats?.alerts ?? [];
  const scores = threats?.scores ?? [];
  const topScore = scores.reduce((max, s) => Math.max(max, s.score), 0);
  const isAnomalous = alerts.length > 0 || scores.some((s) => s.level === 'HIGH');

  return (
    <section
      aria-labelledby="threat-detections-title"
      className={`w-full rounded-2xl border p-5 backdrop-blur-xl transition-colors duration-300 relative overflow-hidden ${
        isAnomalous
          ? 'border-[#e11d2e]/50 bg-gradient-to-r from-[#e11d2e]/15 via-[#0d1527] to-[#070b14] shadow-[0_0_30px_rgba(225,29,46,0.2)]'
          : 'border-white/10 bg-[#0d1527]/70 shadow-[0_4px_24px_rgba(0,0,0,0.3)]'
      }`}
    >
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-center space-x-3.5">
          <div
            className={`p-3 rounded-xl border flex items-center justify-center ${
              isAnomalous
                ? 'bg-[#e11d2e]/20 border-[#e11d2e]/50 text-[#ff4d5a]'
                : 'bg-emerald-500/15 border-emerald-500/30 text-emerald-400'
            }`}
          >
            {isAnomalous ? <ShieldAlert className="w-6 h-6" /> : <ShieldCheck className="w-6 h-6" />}
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <span className="text-[10px] font-mono uppercase tracking-widest text-white/50">
                Behaviour scoring
              </span>
              {dataMode === 'demo' && (
                <span className="text-[10px] font-mono px-2 py-0.5 rounded font-bold uppercase tracking-wider bg-amber-500/15 text-amber-300 border border-amber-500/30">
                  Demo data
                </span>
              )}
            </div>
            <h3
              id="threat-detections-title"
              className="font-heading font-black text-lg text-white uppercase tracking-wider mt-0.5"
            >
              Threat Detections
            </h3>
            <p className="text-xs text-white/70 font-sans mt-0.5">
              {threats
                ? `${alerts.length} login-attack alert(s); highest user risk score ${topScore}.`
                : 'Brute force, password spray and credential stuffing detection.'}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void fetchThreats()}
          aria-label="Refresh threat detections"
          className="p-1.5 rounded-lg text-white/50 hover:text-white hover:bg-white/5 focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          {threatsLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
        </button>
      </div>

      {threatsError && (
        <p role="status" className="mt-3 text-xs font-mono text-amber-300">
          {threatsError}{' '}
          {dataMode === 'live' && !session && (
            <button type="button" onClick={() => setSignInOpen(true)} className="underline text-white/80">
              Sign in
            </button>
          )}
        </p>
      )}

      {threats && (
        <div className="mt-4 grid grid-cols-2 gap-4">
          <div>
            <h4 className="text-[10px] font-mono uppercase tracking-wider text-white/50 mb-1.5">Alerts</h4>
            {alerts.length === 0 ? (
              <p className="text-xs text-emerald-300/80 font-mono">No login attacks detected.</p>
            ) : (
              <ul className="space-y-1.5">
                {alerts.map((a, i) => (
                  <li
                    key={`${a.type}-${a.source_ip}-${a.window_start}-${i}`}
                    className="p-2 rounded-lg border border-[#e11d2e]/30 bg-[#e11d2e]/10 text-[11px] font-mono"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-bold text-[#ff4d5a]">{ALERT_LABEL[a.type] ?? a.type}</span>
                      <span className="text-white/60">×{a.count}</span>
                    </div>
                    <div className="text-white/70">
                      {a.source_ip}
                      {a.user ? ` → ${a.user}` : ' → many users'}
                    </div>
                    <div className="text-white/40">
                      {formatUtc(a.window_start, '?')} – {formatUtc(a.window_end, '?')}
                    </div>
                    {a.detail && <div className="text-white/60 font-sans">{a.detail}</div>}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <h4 className="text-[10px] font-mono uppercase tracking-wider text-white/50 mb-1.5">User risk scores</h4>
            {scores.length === 0 ? (
              <p className="text-xs text-white/50 font-mono">No users scored yet.</p>
            ) : (
              <ul className="space-y-1.5">
                {scores.slice(0, 6).map((s) => (
                  <li key={s.user} className="flex items-start justify-between gap-2 text-[11px] font-mono">
                    <span className="flex items-center space-x-1.5 text-white/85">
                      <UserX className="w-3 h-3 text-white/40" aria-hidden="true" />
                      <span>{s.user}</span>
                    </span>
                    <span className="text-right">
                      <span className={`px-1.5 py-0.5 rounded border ${LEVEL_CLASS[s.level] ?? ''}`}>
                        {s.score} {s.level}
                      </span>
                      {s.reasons.length > 0 && (
                        <span className="block text-[10px] text-white/40 mt-0.5">{s.reasons.join(', ')}</span>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </section>
  );
};
