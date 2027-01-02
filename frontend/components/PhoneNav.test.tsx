import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Survey } from '../services/progressApi';
import BottomBar, { PhoneTitle } from './PhoneNav';

const { setSelectedSurvey } = vi.hoisted(() => ({ setSelectedSurvey: vi.fn() }));
const surveys = [
  { survey_id: 's1', survey_name: 'Households', is_sample: true },
  { survey_id: 's2', survey_name: 'Markets' },
] as Survey[];
vi.mock('../contexts/SurveyContext', () => ({
  useSurvey: () => ({ surveys, selectedSurvey: surveys[0], isLoading: false, setSelectedSurvey }),
}));
vi.mock('../contexts/ActivityContext', () => ({ useActivity: () => ({ isSurveyBusy: () => false }) }));
vi.mock('../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate: vi.fn() }) }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('BottomBar', () => {
  const bar = (over: Partial<React.ComponentProps<typeof BottomBar>> = {}) => {
    const handlers = { onNavigate: vi.fn(), onHelp: vi.fn(), onLogout: vi.fn() };
    return {
      ...handlers,
      view: render(<BottomBar view="dashboard" noSurveys={false} email="a@example.org" {...handlers} {...over} />),
    };
  };

  it('has four pages one tap away and marks the open one', () => {
    const { view, onNavigate } = bar();
    expect(view.getAllByRole('button').map((b) => b.textContent)).toEqual([
      'Review',
      'Progress',
      'Quality',
      'Team',
      'More',
    ]);
    expect(view.getByRole('button', { current: 'page' }).textContent).toBe('Review');
    fireEvent.click(view.getByRole('button', { name: 'Team' }));
    expect(onNavigate).toHaveBeenCalledWith('enumeratorPerformance');
  });

  it('keeps the rest under More, and closes once one is picked', () => {
    const { view, onNavigate, onLogout } = bar({ view: 'settings' });
    const more = view.getByRole('button', { name: 'More' });
    expect(more.getAttribute('aria-current')).toBe('page');
    fireEvent.click(more);
    fireEvent.click(view.getByRole('button', { name: /^Form/ }));
    expect(onNavigate).toHaveBeenCalledWith('form');
    expect(view.queryByRole('dialog')).toBeNull();
    fireEvent.click(more);
    fireEvent.click(view.getByRole('button', { name: 'Log out' }));
    expect(onLogout).toHaveBeenCalled();
  });

  it('offers only the start before the first survey', () => {
    const { view } = bar({ noSurveys: true });
    fireEvent.click(view.getByRole('button', { name: 'More' }));
    expect(view.getByRole('button', { name: 'Get started' })).toBeTruthy();
    expect(view.queryByRole('button', { name: /^Settings/ })).toBeNull();
    expect(view.getByRole('button', { name: /^Account settings/ })).toBeTruthy();
  });
});

describe('PhoneTitle', () => {
  it('switches survey from its name', () => {
    const onSurveySelect = vi.fn();
    const view = render(<PhoneTitle view="dashboard" onAddSurvey={vi.fn()} onSurveySelect={onSurveySelect} />);
    fireEvent.click(view.getByRole('button', { name: 'Households. Switch survey' }));
    fireEvent.click(view.getByRole('button', { name: 'Markets' }));
    expect(setSelectedSurvey).toHaveBeenCalledWith(surveys[1]);
    expect(onSurveySelect).toHaveBeenCalled();
    expect(view.queryByRole('dialog')).toBeNull();
  });
});
