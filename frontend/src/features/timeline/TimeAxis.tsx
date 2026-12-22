import React, { useMemo } from 'react';
import { useVaultStore } from '@/store/useVaultStore';
import { LogWindow, STATUS_LABEL } from '@/types/log';
import { STATUS_SEGMENT_CLASS, formatTickTime, formatWindowLength } from './statusStyles';

export { formatTickTime } from './statusStyles';

/** One coloured segment per window, in id order; width adapts to the number of windows. */
export const TimeAxis: React.FC = () => {
  const windows = useVaultStore((s) => s.windows);
  const windowSeconds = useVaultStore((s) => s.windowSeconds);
  const hoveredId = useVaultStore((s) => s.hoveredId);
  const setHoveredId = useVaultStore((s) => s.setHoveredId);
  const selectedId = useVaultStore((s) => s.selectedId);
  const setSelectedId = useVaultStore((s) => s.setSelectedId);
  const isScanning = useVaultStore((s) => s.isScanning);
  const scanningIndex = useVaultStore((s) => s.scanningIndex);
  const statusFilter = useVaultStore((s) => s.statusFilter);
  const setStatusFilter = useVaultStore((s) => s.setStatusFilter);

  const sortedWindows = useMemo(() => [...windows].sort((a, b) => a.id - b.id), [windows]);

  if (sortedWindows.length === 0) return null;

  const handleSegmentClick = (w: LogWindow) => {
    if (statusFilter !== 'all' && w.status !== statusFilter) setStatusFilter('all');
    setSelectedId(w.id);
  };

  // Many windows: label only every n-th tick so the labels stay readable.
  const labelEvery = Math.max(1, Math.ceil(sortedWindows.length / 12));
  const columns = { gridTemplateColumns: `repeat(${sortedWindows.length}, minmax(0, 1fr))` };

  return (
    <div className="w-full rounded-xl border border-white/10 bg-[#0d1527]/60 p-4 backdrop-blur-md">
      <div className="flex items-center justify-between mb-3">
        <span className="font-heading text-xs font-semibold uppercase tracking-wider text-white/90">
          Window Timeline (UTC)
        </span>
        <span className="text-[11px] font-mono text-vault-muted">
          {sortedWindows.length} window{sortedWindows.length === 1 ? '' : 's'} ×{' '}
          {formatWindowLength(windowSeconds)}
        </span>
      </div>

      <div className="grid gap-1.5 w-full items-center" style={columns}>
        {sortedWindows.map((w) => {
          const isHovered = hoveredId === w.id;
          const isSelected = selectedId === w.id;
          const isFlashing = isScanning && scanningIndex === w.id;
          const matchesFilter = statusFilter === 'all' || w.status === statusFilter;

          return (
            <button
              key={w.id}
              type="button"
              onClick={() => handleSegmentClick(w)}
              onMouseEnter={() => setHoveredId(w.id)}
              onMouseLeave={() => setHoveredId(null)}
              onFocus={() => setHoveredId(w.id)}
              onBlur={() => setHoveredId(null)}
              aria-label={`Window ${w.id}, ${STATUS_LABEL[w.status]}`}
              aria-pressed={isSelected}
              className={`group relative h-3 rounded-full transition-all duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-white ${
                !matchesFilter ? 'opacity-25 hover:opacity-80' : 'opacity-100'
              } ${
                isFlashing
                  ? 'scale-y-150 bg-emerald-300 ring-2 ring-emerald-400 shadow-[0_0_15px_#10b981] z-20'
                  : isHovered
                    ? 'scale-y-150 ring-2 ring-white z-10'
                    : isSelected
                      ? 'ring-1 ring-[#2f6bff]'
                      : ''
              } ${isFlashing ? 'bg-emerald-300' : STATUS_SEGMENT_CLASS[w.status]}`}
            />
          );
        })}
      </div>

      <div className="grid gap-1.5 w-full mt-2" style={columns}>
        {sortedWindows.map((w, i) => (
          <div
            key={w.id}
            className={`text-center font-mono text-[10px] xl:text-[11px] transition-colors duration-150 truncate ${
              hoveredId === w.id ? 'text-white font-bold' : 'text-vault-muted'
            }`}
          >
            {i % labelEvery === 0 ? formatTickTime(w.start) : ''}
          </div>
        ))}
      </div>
    </div>
  );
};
