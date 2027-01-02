import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Survey } from '../services/progressApi';
import Welcome from './Welcome';

const { setSelectedSurvey, getSurveysToReview, user } = vi.hoisted(() => ({
  setSelectedSurvey: vi.fn(),
  getSurveysToReview: vi.fn(),
  user: { full_name: 'Amina Yusuf' as string | null },
}));
const surveys = [
  { survey_id: 's1', survey_name: 'Households' },
  { survey_id: 's2', survey_name: 'Markets' },
  { survey_id: 't1', survey_name: 'Households (Test 1)', test_copy: { of: 's1' } },
] as Survey[];
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user }) }));
vi.mock('../contexts/SurveyContext', () => ({ useSurvey: () => ({ surveys, setSelectedSurvey }) }));
vi.mock('./SurveyList', () => ({ useNewSurvey: (add: () => void) => add }));
vi.mock('../services/progressApi', () => ({ getSurveysToReview }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  user.full_name = 'Amina Yusuf';
});

describe('Welcome', () => {
  it('greets by first name and opens the survey picked, with what waits in each', async () => {
    getSurveysToReview.mockResolvedValue({ s1: 12, s2: 0, t1: 4 });
    const view = render(<Welcome onAddSurvey={vi.fn()} />);
    expect(view.getByRole('heading').textContent).toBe('Welcome back, Amina');
    await view.findByRole('button', { name: /Households.*12 to review/ });
    fireEvent.click(view.getByRole('button', { name: /Markets.*Nothing to review/ }));
    expect(setSelectedSurvey).toHaveBeenCalledWith(surveys[1]);
    expect(view.queryByText(/Test 1/)).toBeNull();
  });

  it('works without a name, and without the counts', async () => {
    user.full_name = null;
    getSurveysToReview.mockRejectedValue(new Error('offline'));
    const view = render(<Welcome onAddSurvey={vi.fn()} />);
    await Promise.resolve();
    expect(view.getByRole('heading').textContent).toBe('Welcome back');
    expect(view.queryByText(/to review/)).toBeNull();
    expect(view.getByRole('button', { name: 'Households' })).toBeTruthy();
  });
});
