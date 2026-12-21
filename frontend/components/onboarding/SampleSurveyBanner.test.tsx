import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import SampleSurveyBanner from './SampleSurveyBanner';

const context = vi.hoisted(() => ({ selectedSurvey: null as { is_sample?: boolean } | null }));

vi.mock('../../contexts/SurveyContext', () => ({ useSurvey: () => ({ selectedSurvey: context.selectedSurvey }) }));
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate: vi.fn() }) }));

describe('SampleSurveyBanner', () => {
  afterEach(cleanup);

  it('says a sample survey is made up and stays here', () => {
    context.selectedSurvey = { is_sample: true };
    render(<SampleSurveyBanner />);
    expect(screen.getByText(/nothing goes to Kobo/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Add a survey from Kobo' })).toBeTruthy();
  });

  it('shows nothing on a real survey', () => {
    context.selectedSurvey = { is_sample: false };
    const { container } = render(<SampleSurveyBanner />);
    expect(container.textContent).toBe('');
  });
});
