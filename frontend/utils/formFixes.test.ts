import { describe, expect, it } from 'vitest';
import type { LintFinding, LintReport } from '../services/lintApi';
import type { PeopleProblem, PretestFinding, PretestReport } from '../services/pretestApi';
import { fixesOf } from './formFixes';

const problem = (over: Partial<PeopleProblem>): PeopleProblem => ({
  kind: 'never_asked',
  subject: 'q',
  label: null,
  details: '',
  why: 'why',
  fix: 'fix',
  count: 1,
  people: ['1. A farmer'],
  examples: [],
  ...over,
});
const people = (...problems: PeopleProblem[]) => ({ people: 12, problems, interviews: [] });

const read = (...findings: Array<Partial<LintFinding>>) =>
  ({
    findings: findings.map((f) => ({
      check_id: 'missing_required',
      severity: 'warning',
      question_path: null,
      message: 'message',
      details: null,
      why_it_matters: 'why',
      suggested_fix: null,
      auto_rule: null,
      ...f,
    })),
  }) as unknown as LintReport;

const interviewed = (...findings: PretestFinding[]) => ({ findings, checks: [] }) as unknown as PretestReport;

describe('fixesOf', () => {
  it('lists a problem once, however many ways found it, with the cause first', () => {
    const fixes = fixesOf(
      read({
        check_id: 'unreachable_question',
        question_path: 'group/other_source',
        details: '“other” is not in the list.',
        suggested_fix: 'Add it.',
      }),
      interviewed({
        kind: 'never_shown',
        severity: 'error',
        message: '“Which other source?” is never shown',
        details: 'No interview met the condition.',
        questions: ['other_source'],
      }),
      people(problem({ subject: 'other_source', details: 'Skipped.' }))
    );
    expect(fixes).toHaveLength(1);
    expect(fixes[0]).toMatchObject({
      severity: 'error',
      title: '“Which other source?” is never shown',
      details: ['“other” is not in the list.', 'No interview met the condition.'],
      how: 'Add it.',
      people: ['1. A farmer'],
    });
  });

  it('makes one thing to fix of the same slip on many questions, and keeps each one', () => {
    const fixes = fixesOf(read(...['a', 'b', 'c'].map((question_path) => ({ question_path }))), null, null);
    expect(fixes.map((fix) => fix.title)).toEqual(['3 questions can be left blank']);
    expect(fixes[0].findings).toHaveLength(3);
    expect(fixesOf(read({ question_path: 'a' }, { question_path: 'b' }), null, null)).toHaveLength(2);
  });

  it('makes one thing to fix of the questions one condition skips', () => {
    const fixes = fixesOf(
      null,
      null,
      people(
        problem({ subject: 'a', details: 'Same condition' }),
        problem({ subject: 'b', details: 'Same condition', people: ['2. A trader'] }),
        problem({ subject: 'c', details: 'Another' })
      )
    );
    expect(fixes.map((fix) => fix.questions)).toEqual([['a', 'b'], ['c']]);
    expect(fixes[0].summary).toBe('2 of 12 respondents');
  });

  it('puts what stops an interview first, and leaves out the slips of the AI', () => {
    const fixes = fixesOf(
      read({ check_id: 'orphan_choice_list', severity: 'info' }),
      null,
      people(
        problem({ subject: 'a' }),
        problem({ subject: 'never_looked_into', why: null }),
        problem({ subject: 'made_up', kind: 'no_such_question', why: null }),
        problem({ subject: 'A useful check', kind: 'flagged_by_check', why: null, count: 2 }),
        problem({ subject: 'b', kind: 'answer_refused' })
      )
    );
    expect(fixes.map((fix) => fix.severity)).toEqual(['error', 'warning', 'info']);
    expect(fixes[0]).toMatchObject({ questions: ['b'], why: 'why', how: 'fix' });
  });
});
