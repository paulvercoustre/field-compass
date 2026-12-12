import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import HelpPanel from './HelpPanel';

vi.mock('../../contexts/SurveyContext', () => ({ useSurvey: vi.fn() }));
vi.mock('../../contexts/SetupContext', () => ({ useSetup: vi.fn() }));

const survey = { survey_id: 's1', survey_name: 'S', kobo_asset_id: 'a', permission: 'owner' };
const surveys = (list: unknown[]) =>
  vi
    .mocked(useSurvey)
    .mockReturnValue({ surveys: list, selectedSurvey: list[0] ?? null } as unknown as ReturnType<typeof useSurvey>);

describe('HelpPanel', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('is about the page that is open, and closes', () => {
    surveys([survey]);
    vi.mocked(useSetup).mockReturnValue(null);
    const onClose = vi.fn();
    const view = render(<HelpPanel view="dashboard" onClose={onClose} />);
    expect(view.getByRole('heading', { name: 'Reviewing submissions' })).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Close help' }));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('explains getting started to someone with no survey', () => {
    surveys([]);
    vi.mocked(useSetup).mockReturnValue(null);
    expect(
      render(<HelpPanel view="dashboard" onClose={vi.fn()} />).getByRole('heading', { name: 'Getting started' })
    ).toBeTruthy();
  });

  it('brings hidden setup steps back', () => {
    surveys([survey]);
    const show = vi.fn();
    vi.mocked(useSetup).mockReturnValue({ setup: null, hidden: true, hide: vi.fn(), show, refresh: vi.fn() });
    const view = render(<HelpPanel view="qualityOverview" onClose={vi.fn()} />);
    fireEvent.click(view.getByRole('button', { name: 'See the setup steps' }));
    expect(show).toHaveBeenCalled();
  });
});
