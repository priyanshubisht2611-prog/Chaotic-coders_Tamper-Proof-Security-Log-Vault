/**
 * preferences.ts — small per-browser settings kept in localStorage.
 *
 * Why these exist (accessibility):
 *  - keyboard shortcuts: single-key shortcuts must be switchable off (WCAG 2.1.4),
 *    e.g. for speech-input users whose dictated words would trigger them;
 *  - sound: the siren must never start on its own until the user opts in.
 */
export interface Preferences {
  shortcutsEnabled: boolean;
  soundEnabled: boolean;
}

const KEYS: Record<keyof Preferences, string> = {
  shortcutsEnabled: 'sentinel_pref_shortcuts',
  soundEnabled: 'sentinel_pref_sound',
};

const DEFAULTS: Preferences = { shortcutsEnabled: true, soundEnabled: false };

export function loadPreference<K extends keyof Preferences>(name: K): Preferences[K] {
  try {
    if (typeof localStorage === 'undefined') return DEFAULTS[name];
    const raw = localStorage.getItem(KEYS[name]);
    return raw === null ? DEFAULTS[name] : raw === 'true';
  } catch {
    return DEFAULTS[name];
  }
}

export function savePreference<K extends keyof Preferences>(name: K, value: Preferences[K]): void {
  try {
    localStorage.setItem(KEYS[name], String(value));
  } catch {
    // Storage blocked: the setting simply lasts until reload.
  }
}
