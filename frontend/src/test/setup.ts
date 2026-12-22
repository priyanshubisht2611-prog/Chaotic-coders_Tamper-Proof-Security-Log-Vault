/**
 * Shared vitest setup. jsdom does not implement window.scrollTo (framer-motion
 * calls it while measuring height: 'auto' animations), so make it a no-op to
 * keep test output readable. Node-environment tests have no window and skip this.
 */
if (typeof window !== 'undefined') {
  window.scrollTo = () => {};
}

// jsdom has no matchMedia either; components use it for prefers-reduced-motion.
if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = (query: string) =>
    ({
      matches: false,
      media: query,
      onchange: null,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList;
}
