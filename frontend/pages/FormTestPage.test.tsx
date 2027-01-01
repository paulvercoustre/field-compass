import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { FormTestReport } from '../services/formTestApi';
import { isFormTestPage } from '../utils/appUrl';
import { keepForm, keptForm, keptGeneration } from '../utils/testForm';
import FormTestPage from './FormTestPage';

const testForm = vi.fn();
const onGenerate = vi.fn();
let user: { email: string } | null = null;

vi.mock('../services/formTestApi', () => ({
  testForm: (...args: unknown[]) => testForm(...args),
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
    keepForm(null);
    vi.clearAllMocks();
  });

  it('is one address', () => {
    expect(isFormTestPage({ pathname: '/test-form/' })).toBe(true);
    expect(isFormTestPage({ pathname: '/' })).toBe(false);
  });

  it('tests a form without an account, and says nothing of quality checks it has none of', async () => {
    const page = render(<FormTestPage onGenerate={onGenerate} />);
    fireEvent.click(page.getByText('Try a sample form'));
    await page.findByRole('button', { name: /“Which other source\?” is never shown/ });
    expect(page.getByText('1 thing to fix in your form')).toBeTruthy();
    expect(page.queryByText(/quality check/)).toBeNull();
  });

  it('goes into the app to generate simulated responses', async () => {
    user = { email: 'ada@example.org' };
    const page = render(<FormTestPage onGenerate={onGenerate} />);
    fireEvent.click(page.getByText('Try a sample form'));
    fireEvent.click(await page.findByRole('button', { name: 'Generate simulated responses' }));
    expect(onGenerate).toHaveBeenCalledTimes(1);
    expect(keptGeneration()).toBe('asked');
    expect(keptForm()?.name).toBe('Sample household survey');
  });

  it('asks for an account first, and goes on into the app after signing up', async () => {
    const page = render(<FormTestPage onGenerate={onGenerate} />);
    fireEvent.click(page.getByText('Try a sample form'));
    fireEvent.click(await page.findByRole('button', { name: 'Generate simulated responses' }));
    expect(page.getByText('Create your free account')).toBeTruthy();
    expect(page.getByText('Continue with Google').closest('a')?.href).toContain('next=%2Fsimulate');
    expect(onGenerate).not.toHaveBeenCalled();

    user = { email: 'ada@example.org' };
    page.rerender(<FormTestPage onGenerate={onGenerate} />);
    await waitFor(() => expect(onGenerate).toHaveBeenCalledTimes(1));
    expect(keptGeneration()).toBe('asked');
  });

  it('only signs in when only that was asked for', async () => {
    const page = render(<FormTestPage onGenerate={onGenerate} />);
    fireEvent.click(page.getByText('Try a sample form'));
    fireEvent.click(await page.findByRole('button', { name: 'Generate simulated responses' }));
    fireEvent.click(page.getByText(/Back to your results/));
    fireEvent.click(await page.findByRole('button', { name: 'Sign in' }));
    expect(page.getByText('Continue with Google').closest('a')?.href).toContain('next=%2Ftest-form');
    user = { email: 'ada@example.org' };
    page.rerender(<FormTestPage onGenerate={onGenerate} />);
    await page.findByText('Open the app');
    expect(onGenerate).not.toHaveBeenCalled();
    expect(keptGeneration()).toBeNull();
  });

  it('says why a test failed, and can try again', async () => {
    testForm.mockRejectedValueOnce(new Error('Many forms are being tested right now.'));
    const page = render(<FormTestPage onGenerate={onGenerate} />);
    fireEvent.click(page.getByText('Try a sample form'));
    fireEvent.click(await page.findByText('Try again'));
    await waitFor(() => expect(page.getByText('1 thing to fix in your form')).toBeTruthy());
  });
});
