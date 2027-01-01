import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { keepForm, keepGeneration, keptGeneration } from '../utils/testForm';
import SimulatePage from './SimulatePage';

const { surveyFromForm, navigate, refreshSurveys, auth } = vi.hoisted(() => ({
  surveyFromForm: vi.fn(),
  navigate: vi.fn(),
  refreshSurveys: vi.fn(),
  auth: { user: { email: 'ada@example.org', email_verified: true }, emailEnabled: true },
}));
vi.mock('../services/formTestApi', () => ({ surveyFromForm }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('../contexts/SurveyContext', () => ({ useSurvey: () => ({ refreshSurveys }) }));
vi.mock('../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));

const FORM = { name: 'Households.xlsx', form: { survey: [], choices: [], has_audit: false } };
const MADE = { survey_id: 's-1', survey_name: 'Households' };
const page = (
  <StrictMode>
    <SimulatePage />
  </StrictMode>
);

describe('SimulatePage', () => {
  beforeEach(() => {
    auth.user = { email: 'ada@example.org', email_verified: true };
    keepForm(FORM);
    surveyFromForm.mockResolvedValue(MADE);
    refreshSurveys.mockResolvedValue([MADE]);
  });
  afterEach(() => {
    cleanup();
    keepForm(null);
    vi.clearAllMocks();
  });

  it('generates once and opens the survey', async () => {
    keepGeneration('asked');
    const { getByRole } = render(page);
    expect(getByRole('status').textContent).toContain('Generating simulated responses');
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ view: 'dashboard', survey: MADE }));
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(surveyFromForm.mock.calls).toEqual([[FORM]]);
    expect(keptGeneration()).toBeNull();
  });

  it('goes on while the person is elsewhere, without bringing them back or starting twice', async () => {
    let finish: (made: typeof MADE) => void = () => undefined;
    surveyFromForm.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    keepGeneration('asked');
    render(page).unmount();
    render(page).unmount();
    await act(async () => finish(MADE));
    expect(surveyFromForm).toHaveBeenCalledTimes(1);
    expect(refreshSurveys).toHaveBeenCalledTimes(1);
    expect(navigate).not.toHaveBeenCalled();
  });

  it('says why it failed, and can try again', async () => {
    surveyFromForm.mockRejectedValueOnce(new Error('The AI is busy.'));
    keepGeneration('asked');
    const { findByRole } = render(page);
    expect((await findByRole('alert')).textContent).toBe('The AI is busy.');
    fireEvent.click(await findByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
  });

  it('does not send again by itself after a reload', () => {
    keepGeneration('sent');
    const { getByText } = render(page);
    expect(getByText(/This page was reloaded/)).toBeTruthy();
    expect(surveyFromForm).not.toHaveBeenCalled();
  });

  it('waits for the email address to be confirmed', async () => {
    auth.user = { email: 'ada@example.org', email_verified: false };
    keepGeneration('asked');
    const view = render(page);
    expect(view.getByText('Confirm your email address first')).toBeTruthy();
    expect(surveyFromForm).not.toHaveBeenCalled();
    auth.user = { email: 'ada@example.org', email_verified: true };
    view.rerender(
      <StrictMode>
        <SimulatePage />
      </StrictMode>
    );
    await waitFor(() => expect(navigate).toHaveBeenCalledTimes(1));
  });

  it('asks for a form when there is none', () => {
    keepForm(null);
    const { getByRole } = render(page);
    expect(getByRole('button', { name: 'Test a form' })).toBeTruthy();
  });
});
