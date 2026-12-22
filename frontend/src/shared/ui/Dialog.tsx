import React, { RefObject, useRef } from 'react';
import { useFocusTrap } from './useFocusTrap';

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  /** id of the element that names the dialog (its heading). */
  labelledBy: string;
  describedBy?: string;
  initialFocusRef?: RefObject<HTMLElement>;
  className?: string;
  children: React.ReactNode;
}

/**
 * Accessible modal dialog: focus moves in, Tab stays inside, Escape and a
 * click on the backdrop close it, and focus returns to the opener.
 */
export const Dialog: React.FC<DialogProps> = ({
  open,
  onClose,
  labelledBy,
  describedBy,
  initialFocusRef,
  className = '',
  children,
}) => {
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef, open, onClose, initialFocusRef);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        tabIndex={-1}
        className={`relative w-full max-w-lg p-6 rounded-2xl bg-[#0d1527] border border-white/10 shadow-[0_16px_50px_rgba(0,0,0,0.8)] text-white overflow-hidden focus:outline-none ${className}`}
      >
        {children}
      </div>
    </div>
  );
};
