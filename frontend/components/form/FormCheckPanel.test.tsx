import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PeopleReport, PretestReport, PretestRun } from '../../services/pretestApi';
import type { LintReport } from '../../services/lintApi';
import FormCheckPanel from './FormCheckPanel';

const pretestForm = vi.fn();
const lintSurvey = vi.fn();
const adoptLintRules = vi.fn();
const fetchPretestRuns = vi.fn();
const fetchPretestRun = vi.fn();

vi.mock('../../services/pretestApi', () => ({
  pretestForm: (...args: unknown[]) => pretestForm(...args),
  fetchPretestRuns: (...args: unknown[]) => fetchPretestRuns(...args),
  fetchPretestRun: (...args: unknown[]) => fetchPretestRun(...args),
}));

vi.mock('../../services/lintApi', () => ({
  lintSurvey: (...args: unknown[]) => lintSurvey(...args),
  adoptLintRules: (...args: unknown[]) => adoptLintRules(...args),
}));
vi.mock('../onboarding/MakeTestCopy', () => ({
  default: ({ surveyId, label }: { surveyId: string; label: string }) => (
    <button type="button">
      {label} of {surveyId}
    </button>
  ),
}));

const REPORT: PretestReport = {
  interviews: 60,
  questions: 12,
  questions_reached: 11,
  shortest: 2,
  longest: 11,
  findings: [
    {
      kind: 'never_shown',
      severity: 'error',
      message: '“Age of child” is never shown',
      details: 'No interview met the condition.',
      questions: ['child_age'],
    },
  ],
  checks: [
    { name: 'interview_on_weekend', built_in: true, status: 'fires', details: 'Saturday.', example: null },
    { name: 'Big household', built_in: false, status: 'always', details: 'Wrong way.', example: { hh_size: '4' } },
  ],
  not_tested: [],
  complete: true,
  form_logic_missing: false,
};

const READ = {
  findings: [
    {
      check_id: 'unbounded_numeric',
      severity: 'warning',
      question_path: 'hh_size',
      message: '“Household size” accepts any number',
      details: null,
      why_it_matters: 'A typing slip goes through.',
      suggested_fix: 'constraint: . <= 30',
      auto_rule: { expression: '${hh_size} > 30' },
    },
  ],
} as unknown as LintReport;

const PEOPLE: PeopleReport = {
  people: 12,
  problems: [
    {
      kind: 'answer_refused',
      subject: 'hh_size',
      label: '“Household size”',
      details: 'The constraint `. < 12` refused it.',
      why: 'A household of 14 is common here.',
      fix: 'Raise the limit to 30.',
      count: 2,
      people: ['1. A grandmother', '2. A farmer'],
      examples: ['14', '16'],
    },
  ],
  interviews: [
    {
      who: '1. A grandmother',
      questions_asked: 9,
      answers: [{ question: '“Comments”', answer: 'The well dried up in June.' }],
    },
  ],
};

const aRun = (run_id: string, said: string): PretestRun => ({
  run_id,
  created_at: '2026-12-24T10:00:00Z',
  created_by: 'paul',
  people: 12,
  problems: 1,
  report: {
    ...PEOPLE,
    interviews: [{ ...PEOPLE.interviews[0], answers: [{ question: '“Comments”', answer: said }] }],
  },
});

const FRENCH = 'label::French (fr)';

describe('FormCheckPanel', () => {
  afterEach(cleanup);
  beforeEach(() => {
    vi.clearAllMocks();
    fetchPretestRuns.mockResolvedValue([]);
    lintSurvey.mockResolvedValue(READ);
    pretestForm.mockResolvedValue(REPORT);
  });

  it('gives one list from one button, what stops an interview first', async () => {
    const view = render(<FormCheckPanel surveyId="s-1" canEdit canAdopt labelColumn={FRENCH} />);
    expect(lintSurvey).not.toHaveBeenCalled();
    fireEvent.click(view.getByRole('button', { name: 'Check the form' }));

    await waitFor(() => expect(view.getByText('3 things to fix in your form')).toBeTruthy());
    expect(lintSurvey).toHaveBeenCalledWith('s-1', FRENCH);
    expect(pretestForm).toHaveBeenCalledWith('s-1', FRENCH);
    expect(view.getByText('Field Compass read your form, then ran simulated interviews.')).toBeTruthy();
    const first = view.getByRole('region', { name: 'Fix before collecting' });
    expect(first.textContent).toContain('“Age of child” is never shown');
    expect(first.textContent).toContain('“Big household” flags every interview');
    expect(view.getByRole('region', { name: 'Worth fixing' }).textContent).toContain('accepts any number');
    // The first is open.
    expect(view.getByText('No interview met the condition.')).toBeTruthy();
  });

  it('turns a finding into a quality check, for those who may', async () => {
    adoptLintRules.mockResolvedValue([]);
    const view = render(<FormCheckPanel surveyId="s-1" canEdit canAdopt autoRunKey={1} />);
    fireEvent.click(await view.findByRole('button', { name: /accepts any number/ }));
    fireEvent.click(view.getByRole('button', { name: 'Add as quality check' }));
    await waitFor(() => expect(view.queryByRole('button', { name: 'Add as quality check' })).toBeNull());
    expect(adoptLintRules).toHaveBeenCalledWith(
      's-1',
      [{ check_id: 'unbounded_numeric', question_path: 'hh_size' }],
      true,
      undefined
    );
  });

  it('shows what one half found when the other fails, and says so', async () => {
    pretestForm.mockRejectedValue(new Error('This form is too complex.'));
    const view = render(<FormCheckPanel surveyId="s-1" canEdit canAdopt autoRunKey={1} />);
    await waitFor(() => expect(view.getByText('1 thing to fix in your form')).toBeTruthy());
    expect(view.getByRole('alert').textContent).toContain('too complex');
    expect(view.getByText('Field Compass read your form.')).toBeTruthy();
  });

  it('checks again in another label language once there is a result', async () => {
    const view = render(<FormCheckPanel surveyId="s-1" canEdit canAdopt />);
    view.rerender(<FormCheckPanel surveyId="s-1" canEdit canAdopt labelColumn={FRENCH} />);
    expect(lintSurvey).not.toHaveBeenCalled();
    fireEvent.click(view.getByRole('button', { name: 'Check the form' }));
    await view.findByText('3 things to fix in your form');
    view.rerender(<FormCheckPanel surveyId="s-1" canEdit canAdopt labelColumn="label" />);
    await waitFor(() => expect(lintSurvey).toHaveBeenLastCalledWith('s-1', 'label'));
  });

  it('on a test copy, checks unasked, with what its respondents met in the same list', async () => {
    fetchPretestRuns.mockResolvedValue([aRun('r-1', 'The well dried up in June.')]);
    fetchPretestRun.mockResolvedValue(aRun('r-1', 'The well dried up in June.'));
    const view = render(<FormCheckPanel surveyId="copy-1" canEdit canAdopt copyOf="s-1" />);

    await waitFor(() => expect(view.getByText('4 things to fix in your form')).toBeTruthy());
    fireEvent.click(view.getByRole('button', { name: /“Household size” refuses an answer/ }));
    expect(view.getByText('Answers given: 14 · 16')).toBeTruthy();
    expect(view.getByRole('button', { name: 'Try again with the latest form of s-1' })).toBeTruthy();
    expect(view.queryByRole('button', { name: /Make a test copy/ })).toBeNull();
  });

  it('keeps earlier runs within reach, apart from the form as it is now', async () => {
    const runs = [aRun('r-2', 'The road floods.'), aRun('r-1', 'The well dried up in June.')];
    fetchPretestRuns.mockResolvedValue(runs);
    fetchPretestRun.mockImplementation(async (_survey: string, id: string) => runs.find((run) => run.run_id === id));
    const view = render(<FormCheckPanel surveyId="s-1" canEdit canAdopt />);
    fireEvent.change(await view.findByRole('combobox', { name: 'Earlier run' }), { target: { value: 'r-1' } });
    await waitFor(() => expect(view.getAllByText('The well dried up in June.').length).toBeGreaterThan(0));
    expect(view.getByText('Field Compass ran simulated interviews.')).toBeTruthy();
  });

  it('leaves making a test copy out for viewers', () => {
    const view = render(<FormCheckPanel surveyId="s-1" canEdit={false} canAdopt={false} />);
    expect(view.queryByRole('button', { name: /Make a test copy/ })).toBeNull();
    expect(view.getByRole('button', { name: 'Check the form' })).toBeTruthy();
  });
});
