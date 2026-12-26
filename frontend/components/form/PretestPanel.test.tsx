import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PeopleReport, PretestReport, PretestRun } from '../../services/pretestApi';
import PretestPanel from './PretestPanel';

const pretestForm = vi.fn();
const fetchPretestRuns = vi.fn();
const fetchPretestRun = vi.fn();

vi.mock('../../services/pretestApi', () => ({
  pretestForm: (...args: unknown[]) => pretestForm(...args),
  fetchPretestRuns: (...args: unknown[]) => fetchPretestRuns(...args),
  fetchPretestRun: (...args: unknown[]) => fetchPretestRun(...args),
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

const PEOPLE: PeopleReport = {
  people: 12,
  problems: [
    {
      kind: 'answer_refused',
      subject: 'hh_size',
      label: '“Household size”',
      details: 'The constraint `. < 12` refused it.',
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

describe('PretestPanel', () => {
  afterEach(cleanup);
  beforeEach(() => {
    vi.clearAllMocks();
    fetchPretestRuns.mockResolvedValue([]);
  });

  it('lists what to fix in the form and its checks, and leaves out checks that work', async () => {
    pretestForm.mockResolvedValue(REPORT);
    const view = render(<PretestPanel surveyId="s-1" canEdit labelColumn="label::French (fr)" />);
    expect(pretestForm).not.toHaveBeenCalled();
    fireEvent.click(view.getByRole('button', { name: 'Only test the form' }));

    await waitFor(() => expect(view.getByText('What to fix before the pilot (2)')).toBeTruthy());
    expect(pretestForm).toHaveBeenCalledWith('s-1', 'label::French (fr)');
    // The first is open.
    expect(view.getByText('No interview met the condition.')).toBeTruthy();

    fireEvent.click(view.getByRole('button', { name: /“Big household” flags every interview/ }));
    expect(view.getAllByText(/For example: hh_size = 4/).length).toBeGreaterThan(0);
    expect(view.queryByText('No interview met the condition.')).toBeNull();
  });

  it('opens the last kept run, and an earlier one from the menu', async () => {
    const runs = [aRun('r-2', 'The road floods.'), aRun('r-1', 'The well dried up in June.')];
    fetchPretestRuns.mockResolvedValue(runs);
    fetchPretestRun.mockImplementation(async (_survey: string, id: string) => runs.find((run) => run.run_id === id));
    const view = render(<PretestPanel surveyId="s-1" canEdit />);
    await waitFor(() => expect(view.getAllByText('The road floods.').length).toBeGreaterThan(0));

    fireEvent.change(view.getByRole('combobox', { name: 'Run' }), { target: { value: 'r-1' } });
    await waitFor(() => expect(view.getAllByText('The well dried up in June.').length).toBeGreaterThan(0));
    expect(view.queryByText('The road floods.')).toBeNull();
  });

  it('on a test copy, shows both kinds of result unasked, and tries again from the original', async () => {
    pretestForm.mockResolvedValue(REPORT);
    fetchPretestRuns.mockResolvedValue([aRun('r-1', 'The well dried up in June.')]);
    fetchPretestRun.mockResolvedValue(aRun('r-1', 'The well dried up in June.'));
    const view = render(<PretestPanel surveyId="copy-1" canEdit copyOf="s-1" />);

    await waitFor(() => expect(view.getByText('What to fix before the pilot (3)')).toBeTruthy());
    fireEvent.click(view.getByRole('button', { name: /“Household size” refuses an answer/ }));
    expect(view.getByText('They answered: 14 · 16')).toBeTruthy();
    expect(view.getByRole('button', { name: 'Try again with the latest form of s-1' })).toBeTruthy();
    expect(view.queryByRole('button', { name: /Make a test copy/ })).toBeNull();
  });

  it('still shows the kept run when the form could not be tested', async () => {
    pretestForm.mockRejectedValue(new Error('This form is too complex.'));
    fetchPretestRuns.mockResolvedValue([aRun('r-1', 'The road floods.')]);
    fetchPretestRun.mockResolvedValue(aRun('r-1', 'The road floods.'));
    const view = render(<PretestPanel surveyId="copy-1" canEdit copyOf="s-1" />);
    await waitFor(() => expect(view.getByRole('alert').textContent).toContain('too complex'));
    expect(view.getByText('What to fix before the pilot (1)')).toBeTruthy();
  });

  it('leaves making a test copy out for viewers', () => {
    const view = render(<PretestPanel surveyId="s-1" canEdit={false} />);
    expect(view.queryByRole('button', { name: /Make a test copy/ })).toBeNull();
    expect(view.getByRole('button', { name: 'Only test the form' })).toBeTruthy();
  });
});
