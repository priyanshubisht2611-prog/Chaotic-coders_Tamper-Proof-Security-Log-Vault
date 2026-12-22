import React, { useCallback, useState } from 'react';
import { History, Loader2, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import { useVaultStore, describeError } from '@/store/useVaultStore';
import {
  ApiAuditEntry,
  ApiAuditVerifyResponse,
  fetchAuditTrail,
  verifyAuditTrail,
} from '@/services/apiClient';
import { CollapsiblePanel } from '@/shared/ui/CollapsiblePanel';
import { formatUtc } from '@/features/timeline/statusStyles';

const summarizeDetails = (details: Record<string, unknown>): string => {
  const text = Object.entries(details ?? {})
    .map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : String(v)}`)
    .join(' ');
  return text.length > 120 ? `${text.slice(0, 117)}…` : text;
};

/**
 * Who did what (GET /api/audit) plus the backend's check that the audit
 * trail's own hash chain is unbroken (GET /api/audit/verify).
 */
export const AuditTrailPanel: React.FC = () => {
  const dataMode = useVaultStore((s) => s.dataMode);
  const session = useVaultStore((s) => s.session);
  const setSignInOpen = useVaultStore((s) => s.setSignInOpen);

  const [entries, setEntries] = useState<ApiAuditEntry[] | null>(null);
  const [verify, setVerify] = useState<ApiAuditVerifyResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (dataMode !== 'live' || !session) return;
    setLoading(true);
    setError(null);
    try {
      const [trail, check] = await Promise.all([fetchAuditTrail(50), verifyAuditTrail()]);
      setEntries(trail.entries ?? []);
      setVerify(check);
    } catch (err) {
      setError(describeError(err, 'Audit trail unavailable'));
    } finally {
      setLoading(false);
    }
  }, [dataMode, session]);

  const badge =
    verify === null ? undefined : verify.intact ? (
      <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-emerald-500/40 bg-emerald-500/10 text-emerald-300">
        chain intact
      </span>
    ) : (
      <span className="text-[10px] font-mono px-2 py-0.5 rounded border border-[#e11d2e]/50 bg-[#e11d2e]/15 text-[#ff4d5a]">
        chain broken
      </span>
    );

  return (
    <CollapsiblePanel
      eyebrow="Hash-chained log of actions"
      title="Audit Trail"
      icon={<History className="w-4 h-4" />}
      onOpen={() => void load()}
      badge={badge}
      tone={verify && !verify.intact ? 'alert' : 'normal'}
    >
      {dataMode === 'demo' ? (
        <p className="text-white/50">The audit trail is recorded by the live backend; demo data has none.</p>
      ) : !session ? (
        <p className="text-white/50">
          <button type="button" onClick={() => setSignInOpen(true)} className="underline text-white/80">
            Sign in
          </button>{' '}
          to read the audit trail.
        </p>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            {verify ? (
              <p
                className={`flex items-center space-x-1.5 font-mono ${verify.intact ? 'text-emerald-300' : 'text-[#ff4d5a]'}`}
              >
                {verify.intact ? <ShieldCheck className="w-3.5 h-3.5" /> : <ShieldAlert className="w-3.5 h-3.5" />}
                <span>
                  {verify.intact
                    ? `All ${verify.entries} entries link correctly`
                    : `Broken at entry #${verify.first_bad_seq ?? '?'} of ${verify.entries}`}
                </span>
              </p>
            ) : (
              <span className="text-white/40 font-mono">Not checked yet</span>
            )}
            <button
              type="button"
              onClick={() => void load()}
              aria-label="Reload audit trail"
              className="p-1 rounded text-white/50 hover:text-white focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
            >
              {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            </button>
          </div>
          {error && (
            <p role="alert" className="text-[#ff4d5a] font-mono">
              {error}
            </p>
          )}
          {entries && entries.length === 0 && <p className="text-white/40 font-mono">No entries yet.</p>}
          {entries && entries.length > 0 && (
            <ol className="space-y-1.5 max-h-72 overflow-y-auto pr-1" aria-label="Audit entries, newest first">
              {entries.map((e) => (
                <li key={e.seq} className="p-2 rounded-lg bg-black/30 border border-white/5 font-mono text-[10px] space-y-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-white font-bold">
                      #{e.seq} {e.action}
                    </span>
                    <span className="text-white/40">{formatUtc(e.timestamp)}</span>
                  </div>
                  <div className="text-white/60">
                    {e.actor} ({e.role}){e.source_ip ? ` from ${e.source_ip}` : ''}
                  </div>
                  {Object.keys(e.details ?? {}).length > 0 && (
                    <div className="text-white/45 break-all">{summarizeDetails(e.details)}</div>
                  )}
                  <div className="text-white/30" title={e.entry_hash}>
                    hash {e.entry_hash.slice(0, 16)}…
                  </div>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </CollapsiblePanel>
  );
};
