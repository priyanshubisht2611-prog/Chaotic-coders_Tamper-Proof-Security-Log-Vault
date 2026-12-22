import React from 'react';
import { ShieldCheck, ShieldAlert, HelpCircle, Clock } from 'lucide-react';
import { WindowStatus, STATUS_LABEL } from '@/types/log';

/** One place for the colours and icons of each window status. */
export const STATUS_BADGE_CLASS: Record<WindowStatus, string> = {
  intact: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-400',
  tampered: 'border-[#e11d2e]/60 bg-[#e11d2e]/20 text-[#e11d2e] font-bold',
  missing: 'border-neutral-600 bg-neutral-800/60 text-neutral-400',
  pending_anchor: 'border-sky-500/40 bg-sky-500/10 text-sky-300',
};

export const STATUS_CARD_CLASS: Record<WindowStatus, string> = {
  intact:
    'border-emerald-500/30 bg-[#0d1527]/90 text-white shadow-[0_0_15px_rgba(16,185,129,0.12)] hover:border-emerald-400/60 hover:shadow-[0_0_22px_rgba(16,185,129,0.25)]',
  tampered:
    'border-[#e11d2e] bg-[#e11d2e]/10 text-white shadow-[0_0_22px_rgba(225,29,46,0.35)] hover:border-[#ff3849] hover:shadow-[0_0_30px_rgba(225,29,46,0.5)]',
  missing:
    'border-2 border-dashed border-neutral-600/70 bg-neutral-900/30 text-neutral-400 hover:border-neutral-400',
  pending_anchor:
    'border-sky-500/30 bg-[#0d1527]/90 text-white hover:border-sky-400/60 hover:shadow-[0_0_22px_rgba(14,165,233,0.2)]',
};

export const STATUS_SEGMENT_CLASS: Record<WindowStatus, string> = {
  intact: 'bg-emerald-500/80 shadow-[0_0_6px_rgba(16,185,129,0.4)]',
  tampered: 'bg-[#e11d2e] shadow-[0_0_8px_rgba(225,29,46,0.7)] motion-safe:animate-pulse',
  missing: 'bg-neutral-700 border border-neutral-600/50',
  pending_anchor: 'bg-sky-500/60 border border-sky-300/40',
};

export const StatusIcon: React.FC<{ status: WindowStatus; className?: string }> = ({
  status,
  className = 'w-3.5 h-3.5',
}) => {
  switch (status) {
    case 'intact':
      return <ShieldCheck className={className} aria-hidden="true" />;
    case 'tampered':
      return <ShieldAlert className={className} aria-hidden="true" />;
    case 'missing':
      return <HelpCircle className={className} aria-hidden="true" />;
    case 'pending_anchor':
      return <Clock className={className} aria-hidden="true" />;
  }
};

export const StatusBadge: React.FC<{ status: WindowStatus; size?: 'sm' | 'md' }> = ({
  status,
  size = 'sm',
}) => (
  <span
    className={`inline-flex items-center space-x-1.5 rounded-full border font-mono tracking-wide ${
      size === 'sm' ? 'px-2 py-0.5 text-[10px]' : 'px-3 py-1 text-[11px]'
    } ${STATUS_BADGE_CLASS[status]}`}
  >
    <StatusIcon status={status} className={size === 'sm' ? 'w-3.5 h-3.5' : 'w-4 h-4'} />
    <span className="uppercase">{STATUS_LABEL[status]}</span>
  </span>
);

/** "HH:MM" in UTC, or a dash when the time is unknown. */
export const formatTickTime = (isoString: string | null): string => {
  if (!isoString) return '--:--';
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return isoString.substring(11, 16) || '--:--';
  return `${d.getUTCHours().toString().padStart(2, '0')}:${d.getUTCMinutes().toString().padStart(2, '0')}`;
};

/** "YYYY-MM-DD HH:MM:SS UTC" or a placeholder. */
export const formatUtc = (iso: string | null | undefined, missing = 'Not recorded'): string => {
  if (!iso) return missing;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toISOString().replace('T', ' ').slice(0, 19)} UTC`;
};

/** Human length of one window, e.g. 3600 -> "1 h", 30 -> "30 s". */
export const formatWindowLength = (seconds: number | null): string => {
  if (!seconds) return 'unknown length';
  if (seconds % 3600 === 0) return `${seconds / 3600} h`;
  if (seconds % 60 === 0) return `${seconds / 60} min`;
  return `${seconds} s`;
};

export const shortHash = (hash: string | null, length = 8): string =>
  hash ? `${hash.slice(0, length)}…` : '—';
