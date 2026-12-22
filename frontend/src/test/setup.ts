/**
 * Shared vitest setup. jsdom does not implement window.scrollTo (framer-motion
 * calls it while measuring height: 'auto' animations), so make it a no-op to
 * keep test output readable. Node-environment tests have no window and skip this.
 */
if (typeof window !== 'undefined') {
  window.scrollTo = () => {};
}
