import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import * as api from '../../services/suggestedChecksApi';
import NoticeLine from './NoticeLine';
import { useAutomaticChecksNotice } from './useAutomaticChecksNotice';

const navigate = vi.fn();
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));
vi.mock('../../contexts/SurveyContext', () => ({ useSurvey: vi.fn() }));
vi.mock('../../contexts/SetupContext', () => ({ useSetup: vi.fn() }));
vi.mock('../../services/suggestedChecksApi', () => ({ undoSuggestedChecks: vi.fn() }));

const refresh = vi.fn();
const turnedOn: api.TurnedOn = {
  at: '2026-12-13T10:00:00Z',
  automatic: true,
  by: null,
  submissions: 120,
  checks: ['a', 'b', 'c', 'd', 'e'].map((key) => ({ key, title: key, setting: '', flagged: 1 })),
};

const setup = (automatic: api.TurnedOn | null) =>
  vi.mocked(useSetup).mockReturnValue({
    setup: {
      kobo_connected: true,
      has_submissions: true,
      checks_on: true,
      decided: false,
      automatic_checks: automatic,
    },
    hidden: false,
    hide: vi.fn(),
    show: vi.fn(),
    refresh,
  });

const as = (permission: 'owner' | 'editor' | 'viewer') =>
  vi.mocked(useSurvey).mockReturnValue({
    selectedSurvey: { survey_id: 's1', survey_name: 'S', kobo_asset_id: 'a', permission },
  } as unknown as ReturnType<typeof useSurvey>);

const Shown = () => {
  const notice = useAutomaticChecksNotice();
  return notice && <NoticeLine notice={notice} />;
};

describe('useAutomaticChecksNotice', () => {
  beforeEach(() => {
    localStorage.clear();
    as('editor');
    setup(turnedOn);
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('says what was turned on, and leads to review them', () => {
    const view = render(<Shown />);
    expect(view.getByText(/We turned on 5 checks based on your first 120 submissions/)).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Review them' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'settings', tab: 'quality' });
    expect(view.container.textContent).toBe('');
  });

  it('undoes them', async () => {
    vi.mocked(api.undoSuggestedChecks).mockResolvedValue({ skipped: false, turned_on: null, config_data: {} });
    const view = render(<Shown />);
    fireEvent.click(view.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(api.undoSuggestedChecks).toHaveBeenCalledWith('s1'));
    expect(refresh).toHaveBeenCalled();
  });

  it('stays dismissed', () => {
    const view = render(<Shown />);
    fireEvent.click(view.getByRole('button', { name: 'Dismiss' }));
    expect(view.container.textContent).toBe('');
    cleanup();
    expect(render(<Shown />).container.textContent).toBe('');
  });

  it('shows nothing to viewers, or when nothing was turned on by itself', () => {
    as('viewer');
    expect(render(<Shown />).container.textContent).toBe('');
    cleanup();
    as('owner');
    setup(null);
    expect(render(<Shown />).container.textContent).toBe('');
  });
});
