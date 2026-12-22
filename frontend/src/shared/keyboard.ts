/**
 * keyboard.ts — when a global shortcut must NOT fire.
 *
 * Single-key shortcuts (V, A, D, R, E, S, C) are handy for demos but harmful
 * while typing or when a dialog is open, and some users need them off
 * entirely (WCAG 2.1.4). Every global key handler calls this first.
 */
export function shouldIgnoreShortcut(e: KeyboardEvent, shortcutsEnabled: boolean): boolean {
  if (!shortcutsEnabled) return true;
  if (e.ctrlKey || e.altKey || e.metaKey) return true;
  if (e.defaultPrevented) return true;

  const target = e.target;
  if (target && typeof (target as Element).closest === 'function') {
    const el = target as HTMLElement;
    if (
      el.tagName === 'INPUT' ||
      el.tagName === 'TEXTAREA' ||
      el.tagName === 'SELECT' ||
      el.isContentEditable
    ) {
      return true;
    }
    // Keys pressed inside a dialog belong to that dialog.
    if (el.closest('[role="dialog"], [role="alertdialog"]')) return true;
  }
  // Any open modal dialog owns the keyboard, even if focus slipped outside it.
  if (typeof document !== 'undefined' && document.querySelector('[aria-modal="true"]')) return true;
  return false;
}
