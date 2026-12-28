import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormTestReport } from '../services/formTestApi';
import FormTestPage, { isFormTestPage } from './FormTestPage';

const testForm = vi.fn();
const testFormWithPeople = vi.fn();
let user: { email: string } | null = null;

vi.mock('../services/formTestApi', () => ({
  testForm: (...args: unknown[]) => testForm(...args),
  testFormWithPeople: (...args: unknown[]) => testFormWithPeople(...args),
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({ user, emailEnabled: false, signInProviders: ['google'], refreshUser: vi.fn() }),
}));

const REPORT: FormTestReport = {
  lint: {
    findings: [],
    by_severity: {},
    counts: {},
    checks_run: [],
    checks_failed: [],
    question_count: 13,
    has_audit: true,
  },
  pretest: {
    interviews: 60,
    questions: 13,
    questions_reached: 12,
    shortest: 2,
    longest: 12,
    findings: [
      {
        kind: 'never_shown',
        severity: 'error',
        message: '“Which other source?” is never shown',
        details: '',
        questions: [],
      },
    ],
    checks: [],
    not_tested: [],
    complete: true,
    form_logic_missing: false,
  },
};

describe('FormTestPage', () => {
  beforeEach(() => {
    user = null;
    testForm.mockResolvedValue(REPORT);
  });
  afterEach(() => {
    cleanup();
    sessionStorage.clear();
    vi.clearAllMocks();
  });

  it('is one address', () => {
    expect(isFormTestPage({ pathname: '/test-form/' })).toBe(true);
    expect(isFormTestPage({ pathname: '/' })).toBe(false);
  });

  it('tests a form without an account, and says nothing of quality checks it has none of', async () => {
    const page = render(<FormTestPage />);
    fireEvent.click(page.getByText('Try it with a sample form'));
    await page.findByRole('button', { name: /“Which other source\?” is never shown/ });
    expect(page.getByText('1 thing to fix in your form')).toBeTruthy();
    expect(page.queryByText(/quality check/)).toBeNull();
  });

  it('asks for an account before AI respondents, and still has the form afterwards', async () => {
    const page = render(<FormTestPage />);
    fireEvent.click(page.getByText('Try it with a sample form'));
    fireEvent.click(await page.findByText('Create a free account'));
    expect(page.getByText('Create your account')).toBeTruthy();
    expect(page.getByText('Continue with Google').closest('a')?.href).toContain('next=%2Ftest-form');
    expect(testFormWithPeople).not.toHaveBeenCalled();
    page.unmount();

    // Back from Google, signed in.
    user = { email: 'ada@example.org' };
    testFormWithPeople.mockResolvedValue({ people: 12, problems: [], interviews: [] });
    const back = render(<FormTestPage />);
    fireEvent.click(await back.findByRole('button', { name: 'Interview simulated respondents' }));
    await back.findByText('What the 12 simulated respondents answered');
    expect(testFormWithPeople.mock.calls[0][0]).toEqual(testForm.mock.calls[0][0]);
  });

  it('says why a test failed, and can try again', async () => {
    testForm.mockRejectedValueOnce(new Error('Many forms are being tested right now.'));
    const page = render(<FormTestPage />);
    fireEvent.click(page.getByText('Try it with a sample form'));
    fireEvent.click(await page.findByText('Try again'));
    await waitFor(() => expect(page.getByText('1 thing to fix in your form')).toBeTruthy());
  });
});
