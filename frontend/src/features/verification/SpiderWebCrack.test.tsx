// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { SpiderWebCrack } from './SpiderWebCrack';

describe('SpiderWebCrack', () => {
  afterEach(() => cleanup());

  it('renders the four decorative crack paths, hidden from screen readers', () => {
    const { container } = render(<SpiderWebCrack />);
    expect(container.querySelectorAll('path')).toHaveLength(4);
    expect(container.firstElementChild?.getAttribute('aria-hidden')).toBe('true');
  });
});
