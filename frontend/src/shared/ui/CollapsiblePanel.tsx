import React, { useId, useState } from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';

export interface CollapsiblePanelProps {
  /** Small mono label above the title, e.g. "Dual custody". */
  eyebrow: string;
  title: string;
  icon: React.ReactNode;
  /** Optional element on the right of the header (count, status pill). */
  badge?: React.ReactNode;
  defaultOpen?: boolean;
  /** Called every time the panel is opened, e.g. to refresh its data. */
  onOpen?: () => void;
  tone?: 'normal' | 'alert';
  children: React.ReactNode;
}

/** The dashboard's side-panel look, with a real disclosure button (aria-expanded). */
export const CollapsiblePanel: React.FC<CollapsiblePanelProps> = ({
  eyebrow,
  title,
  icon,
  badge,
  defaultOpen = false,
  onOpen,
  tone = 'normal',
  children,
}) => {
  const [open, setOpen] = useState(defaultOpen);
  const bodyId = useId();

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) onOpen?.();
  };

  return (
    <section
      className={`w-full rounded-2xl border transition-colors duration-300 overflow-hidden ${
        tone === 'alert'
          ? 'border-[#e11d2e]/40 bg-gradient-to-r from-[#e11d2e]/10 via-[#0d1527] to-[#070b14]'
          : 'border-white/10 bg-[#0d1527]/70'
      }`}
    >
      <h3 className="m-0">
        <button
          type="button"
          onClick={toggle}
          aria-expanded={open}
          aria-controls={bodyId}
          className="w-full flex items-center justify-between px-5 py-3.5 text-left hover:bg-white/5 transition-colors group focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white"
        >
          <span className="flex items-center space-x-3">
            <span className="p-2 rounded-xl border bg-white/5 border-white/10 text-white/70 flex items-center justify-center">
              {icon}
            </span>
            <span>
              <span className="block text-[10px] font-mono uppercase tracking-widest text-white/50">{eyebrow}</span>
              <span className="block text-sm font-heading font-bold text-white uppercase tracking-wide">{title}</span>
            </span>
          </span>
          <span className="flex items-center space-x-3">
            {badge}
            {open ? (
              <ChevronUp className="w-4 h-4 text-white/40 group-hover:text-white/70" aria-hidden="true" />
            ) : (
              <ChevronDown className="w-4 h-4 text-white/40 group-hover:text-white/70" aria-hidden="true" />
            )}
          </span>
        </button>
      </h3>
      {open && (
        <div id={bodyId} className="px-5 pb-5 pt-2 space-y-3 border-t border-white/5 text-xs">
          {children}
        </div>
      )}
    </section>
  );
};
