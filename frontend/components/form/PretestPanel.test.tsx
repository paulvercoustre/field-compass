import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PeopleReport, PretestReport, PretestRun } from '../../services/pretestApi';
import PretestPanel from './PretestPanel';

const pretestForm = vi.fn();
const pretestWithPeople = vi.fn();
const fetchPretestRuns = vi.fn();
const fetchPretestRun = vi.fn();

vi.mock('../../services/pretestApi', () => ({
  pretestForm: (...args: unknown[]) => pretestForm(...args),
  pretestWithPeople: (...args: unknown[]) => pretestWithPeople(...args),
  fetchPretestRuns: (...args: unknown[]) => fetchPretestRuns(...args),
  fetchPretestRun: (...args: unknown[]) => fetchPretestRun(...args),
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

  it('shows what is wrong with the form, and the checks that need a look first', async () => {
    pretestForm.mockResolvedValue(REPORT);
    const view = render(<PretestPanel surveyId="s-1" canUseAi labelColumn="label::French (fr)" />);
    fireEvent.click(view.getByRole('button', { name: 'Run pre-test' }));

    await waitFor(() => expect(view.getByText('“Age of child” is never shown')).toBeTruthy());
    expect(pretestForm).toHaveBeenCalledWith('s-1', 'label::French (fr)');
    expect(view.getByText(/reached 11 of 12 questions/)).toBeTruthy();
    const always = view.getByText('Always flags');
    const works = view.getByText('Works');
    expect(always.compareDocumentPosition(works) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(view.getByText(/For example: hh_size = 4/)).toBeTruthy();
    expect(view.getByText('Interview on a weekend')).toBeTruthy();
  });

  it('shows what happened to the AI respondents, and what they said', async () => {
    pretestWithPeople.mockResolvedValue(aRun('r-1', 'The well dried up in June.'));
    const view = render(<PretestPanel surveyId="s-1" canUseAi />);
    fireEvent.click(view.getByRole('button', { name: 'Interview AI respondents' }));

    await waitFor(() => expect(view.getByText('“Household size”')).toBeTruthy());
    expect(view.getByText('2 of 12 respondents')).toBeTruthy();
    expect(view.getByText('The well dried up in June.')).toBeTruthy();
  });

  it('opens the last run, and keeps it when new people are interviewed', async () => {
    const earlier = aRun('r-1', 'The well dried up in June.');
    fetchPretestRuns.mockResolvedValue([earlier]);
    fetchPretestRun.mockResolvedValue(earlier);
    pretestWithPeople.mockResolvedValue(aRun('r-2', 'The road floods.'));
    const view = render(<PretestPanel surveyId="s-1" canUseAi />);
    await waitFor(() => expect(view.getByText('The well dried up in June.')).toBeTruthy());

    fireEvent.click(view.getByRole('button', { name: 'Interview new AI respondents' }));
    await waitFor(() => expect(view.getByText('The road floods.')).toBeTruthy());
    const menu = view.getByRole('combobox', { name: 'Run' }) as HTMLSelectElement;
    expect([...menu.options].map((option) => option.value)).toEqual(['r-2', 'r-1']);

    fireEvent.change(menu, { target: { value: 'r-1' } });
    await waitFor(() => expect(view.getByText('The well dried up in June.')).toBeTruthy());
    expect(fetchPretestRun).toHaveBeenLastCalledWith('s-1', 'r-1');
  });

  it('says why when the AI could not be used', async () => {
    pretestWithPeople.mockRejectedValue(new Error('AI features are not set up on this server.'));
    const view = render(<PretestPanel surveyId="s-1" canUseAi />);
    fireEvent.click(view.getByRole('button', { name: 'Interview AI respondents' }));
    await waitFor(() => expect(view.getByRole('alert').textContent).toContain('not set up'));
  });

  it('leaves AI respondents out for viewers', () => {
    const view = render(<PretestPanel surveyId="s-1" canUseAi={false} />);
    expect(view.queryByRole('button', { name: 'Interview AI respondents' })).toBeNull();
  });
});
