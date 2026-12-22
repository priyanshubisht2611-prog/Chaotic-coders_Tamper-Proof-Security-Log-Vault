import React, { useEffect, useState } from 'react';
import { animate, useMotionValue } from 'framer-motion';
import { useVaultStore } from '@/store/useVaultStore';
import { WindowStatus } from '@/types/log';
import { StatusIcon } from './statusStyles';

const CountUp: React.FC<{ value: number }> = ({ value }) => {
  const motionVal = useMotionValue(0);
  const [displayVal, setDisplayVal] = useState(value);

  useEffect(() => {
    const controls = animate(motionVal, value, {
      duration: 0.8,
      ease: 'easeOut',
      onUpdate: (latest) => setDisplayVal(Math.round(latest)),
    });
    return () => controls.stop();
  }, [value, motionVal]);

  return <span>{displayVal}</span>;
};

interface CounterConfig {
  status: WindowStatus;
  title: string;
  description: (count: number) => string;
  text: string;
  idle: string;
  active: string;
  icon: string;
}

const COUNTERS: CounterConfig[] = [
  {
    status: 'intact',
    title: 'Verified Intact',
    description: () => 'Recomputed hash matches the anchor or seal',
    text: 'text-emerald-400',
    idle: 'border-emerald-500/20 from-emerald-950/20 hover:border-emerald-500/40',
    active: 'border-emerald-400 ring-2 ring-emerald-400/80 from-emerald-950/40',
    icon: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
  },
  {
    status: 'tampered',
    title: 'Tampered',
    description: (n) => (n > 0 ? 'Log lines changed after sealing' : 'No hash mismatches'),
    text: 'text-[#e11d2e]',
    idle: 'border-[#e11d2e]/20 from-[#e11d2e]/10 hover:border-[#e11d2e]/40',
    active: 'border-[#ff3849] ring-2 ring-[#e11d2e] from-[#e11d2e]/30',
    icon: 'bg-[#e11d2e]/10 text-[#e11d2e] border-[#e11d2e]/30',
  },
  {
    status: 'missing',
    title: 'Missing',
    description: () => 'Anchored on-chain, local record gone',
    text: 'text-neutral-300',
    idle: 'border-neutral-700/40 from-neutral-900/30 hover:border-neutral-600/50',
    active: 'border-neutral-400 ring-2 ring-neutral-400 from-neutral-800/50',
    icon: 'bg-neutral-800/40 text-neutral-400 border-neutral-700/50',
  },
  {
    status: 'pending_anchor',
    title: 'Pending Anchor',
    description: () => 'Sealed locally, not on-chain yet',
    text: 'text-sky-300',
    idle: 'border-sky-500/20 from-sky-950/20 hover:border-sky-500/40',
    active: 'border-sky-400 ring-2 ring-sky-400/80 from-sky-950/40',
    icon: 'bg-sky-500/10 text-sky-300 border-sky-500/20',
  },
];

/** One clickable counter per status; clicking filters the grid. */
export const SummaryCounters: React.FC = () => {
  const windows = useVaultStore((s) => s.windows);
  const statusFilter = useVaultStore((s) => s.statusFilter);
  const setStatusFilter = useVaultStore((s) => s.setStatusFilter);
  const total = windows.length;

  return (
    <div className="grid grid-cols-4 gap-4 w-full">
      {COUNTERS.map((c) => {
        const count = windows.filter((w) => w.status === c.status).length;
        const isActive = statusFilter === c.status;
        return (
          <button
            key={c.status}
            type="button"
            onClick={() => setStatusFilter(isActive ? 'all' : c.status)}
            aria-pressed={isActive}
            className={`relative overflow-hidden rounded-xl border text-left p-4 backdrop-blur-md transition-all cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-white bg-gradient-to-br via-[#0d1527] to-[#070b14] ${
              isActive ? c.active : c.idle
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <span className={`text-[11px] font-mono uppercase tracking-wider ${c.text}`}>{c.title}</span>
                <div className={`mt-1 font-heading text-3xl font-black tracking-tight ${c.text}`}>
                  <CountUp value={count} />
                  <span className="text-sm font-mono text-white/30 font-normal ml-1">/ {total}</span>
                </div>
                <p className="mt-1 text-[11px] text-vault-muted font-sans leading-snug">{c.description(count)}</p>
              </div>
              <div className={`rounded-xl p-2.5 border ${c.icon}`}>
                <StatusIcon status={c.status} className="h-6 w-6" />
              </div>
            </div>
          </button>
        );
      })}
    </div>
  );
};
