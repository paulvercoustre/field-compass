// @vitest-environment jsdom
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import Sparkline, { SparkBar } from './Sparkline';

const heights = (bars: SparkBar[]) => {
  const { container } = render(<Sparkline bars={bars} label="Flagged" />);
  // Each day's second rectangle: the first only answers a hover.
  return Array.from(container.querySelectorAll('g')).map((g) =>
    Number(g.querySelectorAll('rect')[1]?.getAttribute('height'))
  );
};
const day = (share: number, few = false): SparkBar => ({ share, few, title: '' });

describe('Sparkline', () => {
  it('scales to the highest day with enough submissions', () => {
    expect(heights([day(10), day(20), day(100, true)])).toEqual([10, 20, 20]);
  });

  it('keeps a small share small, however alone', () => {
    expect(heights([day(0), day(5)])).toEqual([1, 5]);
  });

  it('does not fill up on a small share when every day has too few', () => {
    expect(heights([day(50, true), day(0, true)])).toEqual([10, 1]);
  });
});
