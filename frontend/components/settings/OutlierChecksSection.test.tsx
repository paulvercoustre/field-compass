import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AnswerChart, getOutlierLimits, QuestionLimits } from '../../services/outlierLimitsApi';
import { DEFAULT_QUALITY_CHECKS, QualityChecksForm, readQualityChecks } from '../../utils/qualityCheckSettings';
import OutlierChecksSection from './OutlierChecksSection';

vi.mock('../../services/outlierLimitsApi', () => ({ getOutlierLimits: vi.fn() }));

const limitsOf = (name: string, more: Partial<QuestionLimits> = {}): QuestionLimits => ({
  name,
  lower: null,
  upper: 80,
  zero_allowed: false,
  flagged: 1,
  early: false,
  no_limits: null,
  chart: null,
  log_chart: null,
  log_scale: false,
  ...more,
});

const chartOf = (more: Partial<AnswerChart> = {}): AnswerChart => ({
  bars: [
    { from: 20, to: 39, count: 90, flagged: 0 },
    { from: 40, to: 59, count: 41, flagged: 1 },
  ],
  lower: null,
  upper: 0.9,
  ticks: [{ at: 0, value: 20 }],
  below: null,
  above: null,
  ...more,
});

const found = (questions: QuestionLimits[], truncated = false) => ({
  questions,
  submissions: 512,
  submissions_flagged: 42,
  truncated,
});

const renderSection = (initial: Partial<QualityChecksForm> = {}) => {
  let latest: QualityChecksForm = { ...DEFAULT_QUALITY_CHECKS, flag_outliers: true, ...initial };
  const Harness = () => {
    const [checks, setChecks] = useState(latest);
    latest = checks;
    return (
      <OutlierChecksSection
        surveyId="s1"
        checks={checks}
        setChecks={setChecks}
        numericVariables={['age', 'income', 'rooms']}
        questionLabel={() => null}
        canEdit
        controls={{ dirty: false, saving: false, save: vi.fn(), cancel: vi.fn() }}
      />
    );
  };
  return { view: render(<Harness />), checks: () => latest };
};

describe('OutlierChecksSection', () => {
  beforeEach(() => {
    vi.mocked(getOutlierLimits).mockReset();
    vi.mocked(getOutlierLimits).mockResolvedValue(found([]));
  });
  afterEach(cleanup);

  it('shows the limits of each ticked question', async () => {
    vi.mocked(getOutlierLimits).mockResolvedValue(
      found([
        limitsOf('age'),
        limitsOf('income', { lower: 2232, upper: 8355421, zero_allowed: true, flagged: 9 }),
        limitsOf('rooms', { upper: null, flagged: 0, no_limits: 'same_answers' }),
      ])
    );
    const { view } = renderSection({ outlier_variables: ['age', 'income', 'rooms'] });
    await waitFor(() => expect(view.getByText('Flags above 80 · 1 submission')).toBeTruthy());
    expect(view.getByText('Flags below 2,232 (except 0) or above 8,355,421 · 9 submissions')).toBeTruthy();
    expect(view.getByText('Not checked: most answers are the same number.')).toBeTruthy();
  });

  it('says when not every submission was counted', async () => {
    vi.mocked(getOutlierLimits).mockResolvedValue(found([limitsOf('age', { flagged: 9 })], true));
    const { view } = renderSection({ outlier_variables: ['age'] });
    await waitFor(() => expect(view.getByText('Flags above 80 · at least 9 submissions')).toBeTruthy());
  });

  it('says how much is flagged in all, and which limits are early', async () => {
    vi.mocked(getOutlierLimits).mockResolvedValue(found([limitsOf('age', { early: true })]));
    const { view } = renderSection({ outlier_variables: ['age'] });
    await waitFor(() => expect(view.getByText('42 of 512 submissions flagged with these settings.')).toBeTruthy());
    expect(view.getByText('Flags above 80 · 1 submission · early estimate, may still move')).toBeTruthy();
  });

  it('draws the answers, on the scale the limits use until another is picked', async () => {
    vi.mocked(getOutlierLimits).mockResolvedValue(
      found([
        limitsOf('income', {
          chart: chartOf({ above: { count: 2, furthest: 950000 } }),
          log_chart: chartOf(),
          log_scale: true,
        }),
      ])
    );
    const { view, checks } = renderSection({ outlier_variables: ['income'] });
    const scale = await view.findByRole('button', { name: 'Log' });
    expect(scale.getAttribute('aria-pressed')).toBe('true');
    expect(view.queryByText(/Not drawn/)).toBeNull();
    fireEvent.click(view.getByRole('button', { name: 'Normal' }));
    expect(view.getByText('Not drawn: 2 answers further up, the largest 950,000.')).toBeTruthy();
    // Looking at another scale changes no setting.
    expect(checks()).toMatchObject({ outlier_method: 'auto', outlier_log_transform_variables: [] });
    fireEvent.mouseEnter(view.getByTestId('bar-1'));
    expect(view.getByText('40 to 59: 41 answers, 1 flagged')).toBeTruthy();
  });

  it('asks for a threshold and log scales only when a method is picked', () => {
    const { view, checks } = renderSection({ outlier_variables: ['age'], outlier_threshold: 1.5 });
    expect(view.queryByLabelText('Threshold')).toBeNull();
    expect(view.queryByLabelText('Log scale for age')).toBeNull();
    fireEvent.click(view.getByRole('radio', { name: /Z-score/ }));
    expect((view.getByLabelText('Threshold') as HTMLInputElement).value).toBe('3');
    fireEvent.click(view.getByLabelText('Log scale for age'));
    expect(checks()).toMatchObject({ outlier_method: 'zscore', outlier_log_transform_variables: ['age'] });
    // Only a question that is checked has a scale.
    expect(view.queryByLabelText('Log scale for income')).toBeNull();
  });

  it('switches a survey with its own method to automatic limits', () => {
    const { view, checks } = renderSection({ outlier_variables: ['age'], outlier_method: 'iqr' });
    expect(view.getByText(/Limits use IQR × 3/)).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Use automatic limits' }));
    expect(checks().outlier_method).toBe('auto');
  });

  it('works without the limits', async () => {
    vi.mocked(getOutlierLimits).mockRejectedValue(new Error('offline'));
    const { view, checks } = renderSection({ outlier_variables: ['age'] });
    await waitFor(() => expect(getOutlierLimits).toHaveBeenCalled());
    fireEvent.click(view.getByLabelText('income'));
    expect(checks().outlier_variables).toEqual(['age', 'income']);
  });
});

describe('the method a survey starts from', () => {
  it.each([
    [{}, 'auto', 3],
    [{ outlier_method: 'iqr', outlier_threshold: 1.5 }, 'auto', 3],
    [{ outlier_method: 'iqr', outlier_threshold: 4 }, 'iqr', 4],
    [{ flag_outliers: true }, 'iqr', 1.5],
    [{ flag_outliers: true, outlier_method: 'iqr', outlier_threshold: 3 }, 'iqr', 3],
  ] as const)('%o: %s × %s', (stored, method, threshold) => {
    const read = readQualityChecks(stored);
    expect([read.outlier_method, read.outlier_threshold]).toEqual([method, threshold]);
  });
});
