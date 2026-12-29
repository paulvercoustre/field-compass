import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Survey } from '../../services/progressApi';
import SampleSurveyBanner from './SampleSurveyBanner';

const context = vi.hoisted(() => ({ selectedSurvey: null as Partial<Survey> | null }));
const { navigate, refreshSurveys, setSelectedSurvey, deleteSurvey } = vi.hoisted(() => ({
  navigate: vi.fn(),
  refreshSurveys: vi.fn(),
  setSelectedSurvey: vi.fn(),
  deleteSurvey: vi.fn(),
}));

vi.mock('../../contexts/SurveyContext', () => ({
  useSurvey: () => ({ selectedSurvey: context.selectedSurvey, refreshSurveys, setSelectedSurvey }),
}));
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));
vi.mock('../../services/progressApi', () => ({ deleteSurvey }));

const COPY: Partial<Survey> = {
  survey_id: 'copy-1',
  survey_name: 'Households (test 1)',
  is_sample: true,
  is_owner: true,
  test_copy: { of: 's-1', number: 1 },
};

describe('SampleSurveyBanner', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('says a sample survey is made up and stays here', () => {
    context.selectedSurvey = { is_sample: true };
    render(<SampleSurveyBanner />);
    expect(screen.getByText(/Nothing you do here goes to Kobo/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Add a survey from Kobo' })).toBeTruthy();
  });

  it('deletes a test copy once confirmed, and goes back to the survey it copies', async () => {
    const original = { survey_id: 's-1' };
    refreshSurveys.mockResolvedValue([original]);
    deleteSurvey.mockResolvedValue(undefined);
    context.selectedSurvey = COPY;
    render(<SampleSurveyBanner />);
    fireEvent.click(screen.getByRole('button', { name: 'Delete this copy' }));
    expect(deleteSurvey).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Delete copy' }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ view: 'dashboard', survey: original }));
    expect(deleteSurvey).toHaveBeenCalledWith('copy-1');
  });

  it('has no survey to go back to when it was made from an uploaded form', async () => {
    refreshSurveys.mockResolvedValue([{ survey_id: 's-1' }]);
    deleteSurvey.mockResolvedValue(undefined);
    context.selectedSurvey = { ...COPY, test_copy: { of: null, number: 1 } };
    render(<SampleSurveyBanner />);
    expect(screen.getByRole('button', { name: 'Add a survey from Kobo' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Delete this test survey' }));
    expect(screen.queryByText(/The survey it copies/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Delete test survey' }));
    await waitFor(() => expect(setSelectedSurvey).toHaveBeenCalledWith(null));
    expect(navigate).not.toHaveBeenCalled();
  });

  it('leaves deleting a copy to its owner', () => {
    context.selectedSurvey = { ...COPY, is_owner: false };
    render(<SampleSurveyBanner />);
    expect(screen.getByText('Test copy.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Delete this copy' })).toBeNull();
  });

  it('shows nothing on a real survey', () => {
    context.selectedSurvey = { is_sample: false };
    const { container } = render(<SampleSurveyBanner />);
    expect(container.textContent).toBe('');
  });
});
