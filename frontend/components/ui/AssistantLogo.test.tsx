import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { AssistantLogos, AssistantName } from './AssistantLogo';

afterEach(cleanup);

describe('AssistantLogo', () => {
  it('names the assistant next to its mark, which screen readers skip', () => {
    const { container, getByText } = render(<AssistantName assistant="chatgpt" />);
    expect(getByText('ChatGPT')).toBeTruthy();
    expect(container.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('gives each Gemini mark gradients of its own', () => {
    const { container } = render(
      <>
        <AssistantLogos />
        <AssistantName assistant="gemini" />
      </>
    );
    const ids = Array.from(container.querySelectorAll('linearGradient')).map((g) => g.id);
    expect(ids).toHaveLength(6);
    expect(new Set(ids).size).toBe(6);
    // Every gradient a path points at is one on the page.
    const used = Array.from(container.querySelectorAll('path[fill^="url("]')).map((p) =>
      p.getAttribute('fill')!.slice(5, -1)
    );
    expect(used.every((id) => ids.includes(id))).toBe(true);
  });
});
