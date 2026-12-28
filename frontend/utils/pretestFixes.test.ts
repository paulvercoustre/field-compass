import { describe, expect, it } from 'vitest';
import type { PeopleProblem } from '../services/pretestApi';
import { fixesOf } from './pretestFixes';

const problem = (over: Partial<PeopleProblem>): PeopleProblem => ({
  kind: 'never_asked',
  subject: 'q',
  label: null,
  details: '',
  count: 1,
  people: ['1. A farmer'],
  examples: [],
  ...over,
});

const of = (...problems: PeopleProblem[]) => fixesOf(null, { people: 12, problems, interviews: [] });

describe('fixesOf', () => {
  it('makes one thing to fix of the questions one condition skips', () => {
    const fixes = of(
      problem({ subject: 'a', details: 'Same condition' }),
      problem({ subject: 'b', details: 'Same condition', people: ['2. A trader'] }),
      problem({ subject: 'c', details: 'Another' })
    );
    expect(fixes.map((fix) => fix.questions)).toEqual([['a', 'b'], ['c']]);
    expect(fixes[0].summary).toBe('2 of 12 respondents');
  });

  it('puts what stops an interview first, and leaves out the slips of the AI', () => {
    const fixes = of(
      problem({ subject: 'a' }),
      problem({ subject: 'made_up', kind: 'no_such_question' }),
      problem({ subject: 'b', kind: 'answer_refused' })
    );
    expect(fixes.map((fix) => [fix.questions[0], fix.serious])).toEqual([
      ['b', true],
      ['a', false],
    ]);
  });
});
