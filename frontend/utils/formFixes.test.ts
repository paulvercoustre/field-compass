import { describe, expect, it } from 'vitest';
import type { LintFinding, LintReport } from '../services/lintApi';
import type { PretestFinding, PretestReport } from '../services/pretestApi';
import { fixesOf } from './formFixes';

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
      })
    );
    expect(fixes).toHaveLength(1);
    expect(fixes[0]).toMatchObject({
      severity: 'error',
      title: '“Which other source?” is never shown',
      details: ['“other” is not in the list.', 'No interview met the condition.'],
      how: 'Add it.',
    });
  });

  it('makes one thing to fix of the same slip on many questions, and keeps each one', () => {
    const fixes = fixesOf(read(...['a', 'b', 'c'].map((question_path) => ({ question_path }))), null);
    expect(fixes.map((fix) => fix.title)).toEqual(['3 questions can be left blank']);
    expect(fixes[0].findings).toHaveLength(3);
    expect(fixesOf(read({ question_path: 'a' }, { question_path: 'b' }), null)).toHaveLength(2);
  });

  it('puts what stops an interview first', () => {
    const fixes = fixesOf(
      read({ check_id: 'orphan_choice_list', severity: 'info' }, { question_path: 'a' }),
      interviewed({ kind: 'refuses_all', severity: 'error', message: 'm', details: 'd', questions: ['b'] })
    );
    expect(fixes.map((fix) => fix.severity)).toEqual(['error', 'warning', 'info']);
    expect(fixes[0].questions).toEqual(['b']);
  });
});
