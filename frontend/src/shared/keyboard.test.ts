// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { shouldIgnoreShortcut } from './keyboard';

const keyOn = (target: EventTarget, key: string, init: KeyboardEventInit = {}) => {
  let seen: KeyboardEvent | null = null;
  const listener = (e: Event) => {
    seen = e as KeyboardEvent;
  };
  window.addEventListener('keydown', listener);
  target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, ...init }));
  window.removeEventListener('keydown', listener);
  return seen as unknown as KeyboardEvent;
};

describe('shouldIgnoreShortcut', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('allows a plain key on the page when shortcuts are on', () => {
    expect(shouldIgnoreShortcut(keyOn(document.body, 'v'), true)).toBe(false);
  });

  it('ignores everything when shortcuts are switched off', () => {
    expect(shouldIgnoreShortcut(keyOn(document.body, 'v'), false)).toBe(true);
  });

  it('ignores typing in inputs and editable elements', () => {
    const input = document.createElement('input');
    const editable = document.createElement('div');
    editable.contentEditable = 'true';
    document.body.append(input, editable);
    expect(shouldIgnoreShortcut(keyOn(input, 'a'), true)).toBe(true);
    // jsdom does not implement isContentEditable, so emulate what browsers report.
    Object.defineProperty(editable, 'isContentEditable', { value: true });
    expect(shouldIgnoreShortcut(keyOn(editable, 'a'), true)).toBe(true);
  });

  it('ignores keys while a modal dialog is open', () => {
    const dialog = document.createElement('div');
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    document.body.append(dialog);
    expect(shouldIgnoreShortcut(keyOn(document.body, 'r'), true)).toBe(true);
  });

  it('ignores combinations with Ctrl, Alt or Meta', () => {
    expect(shouldIgnoreShortcut(keyOn(document.body, 'c', { ctrlKey: true }), true)).toBe(true);
  });
});
