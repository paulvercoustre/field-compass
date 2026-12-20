import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TrySampleSurvey from './TrySampleSurvey';

const mocks = vi.hoisted(() => ({
  addSampleSurvey: vi.fn(),
  refreshSurveys: vi.fn(),
  setSelectedSurvey: vi.fn(),
  navigate: vi.fn(),
}));

vi.mock('../../services/progressApi', () => ({ addSampleSurvey: mocks.addSampleSurvey }));
vi.mock('../../contexts/SurveyContext', () => ({
  useSurvey: () => ({ refreshSurveys: mocks.refreshSurveys, setSelectedSurvey: mocks.setSelectedSurvey }),
}));
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate: mocks.navigate }) }));

const SAMPLE = { survey_id: 's1', survey_name: 'Sample: household survey', kobo_asset_id: null, is_sample: true };

describe('TrySampleSurvey', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
  });
  afterEach(cleanup);

  it('adds the sample survey and opens it', async () => {
    mocks.addSampleSurvey.mockResolvedValue({ survey_id: 's1', survey_name: SAMPLE.survey_name, created: true });
    mocks.refreshSurveys.mockResolvedValue([SAMPLE]);
    render(<TrySampleSurvey />);
    fireEvent.click(screen.getByRole('button', { name: 'Try a sample survey' }));
    await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith({ view: 'dashboard', survey: SAMPLE }));
    expect(mocks.setSelectedSurvey).toHaveBeenCalledWith(SAMPLE);
  });

  it('says why when it cannot', async () => {
    mocks.addSampleSurvey.mockRejectedValue(new Error('Network error'));
    render(<TrySampleSurvey />);
    fireEvent.click(screen.getByRole('button', { name: 'Try a sample survey' }));
    expect((await screen.findByRole('alert')).textContent).toBe('Network error');
    expect(mocks.navigate).not.toHaveBeenCalled();
  });
});
