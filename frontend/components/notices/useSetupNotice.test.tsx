import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import NoticeLine from './NoticeLine';
import { useSetupNotice } from './useSetupNotice';

const navigate = vi.fn();
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));
vi.mock('../../contexts/SurveyContext', () => ({ useSurvey: vi.fn() }));
vi.mock('../../contexts/SetupContext', () => ({ useSetup: vi.fn() }));

const hide = vi.fn();
const setup = (
  state: Partial<{ kobo_connected: boolean; has_submissions: boolean; checks_on: boolean; decided: boolean }>,
  hidden = false
) =>
  vi.mocked(useSetup).mockReturnValue({
    setup: { kobo_connected: true, has_submissions: true, checks_on: false, decided: false, ...state },
    hidden,
    hide,
    show: vi.fn(),
    refresh: vi.fn(),
  });

const as = (permission: 'owner' | 'editor' | 'viewer', is_sample = false) =>
  vi.mocked(useSurvey).mockReturnValue({
    selectedSurvey: { survey_id: 's1', survey_name: 'S', kobo_asset_id: 'a', permission, is_sample },
  } as unknown as ReturnType<typeof useSurvey>);

const Shown = () => {
  const notice = useSetupNotice();
  return notice && <NoticeLine notice={notice} />;
};

const current = (container: HTMLElement) => container.querySelector('p')?.textContent;

describe('useSetupNotice', () => {
  beforeEach(() => as('owner'));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('marks the next step and offers it', () => {
    setup({ checks_on: false });
    const view = render(<Shown />);
    expect(current(view.container)).toBe('Step 3 of 4: turn on checks');
    fireEvent.click(view.getByRole('button', { name: 'Choose checks' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'settings', tab: 'quality' });
  });

  it('sends a person without a Kobo key to connect it first', () => {
    setup({ kobo_connected: false });
    const view = render(<Shown />);
    expect(current(view.container)).toBe('Step 1 of 4: connect Kobo');
    fireEvent.click(view.getByRole('button', { name: 'Connect' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'userSettings', tab: 'kobo' });
  });

  it('leads a sample survey to its first review, and to Kobo only after', () => {
    as('owner', true);
    setup({ kobo_connected: false, checks_on: true });
    const view = render(<Shown />);
    expect(current(view.container)).toBe('Step 3 of 4: review your first submission');
    expect(view.getByRole('button', { name: 'Review one' })).toBeTruthy();
    cleanup();
    setup({ kobo_connected: false, checks_on: true, decided: true });
    expect(current(render(<Shown />).container)).toBe('Step 4 of 4: connect Kobo');
  });

  it('opens the queue for the first review, or says submissions are on their way', () => {
    setup({ checks_on: true });
    const view = render(<Shown />);
    fireEvent.click(view.getByRole('button', { name: 'Review one' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'dashboard', filters: { review: 'needs_review' } });
    cleanup();
    setup({ checks_on: true, has_submissions: false });
    expect(render(<Shown />).getByText('Step 4 of 4: waiting for submissions from Kobo')).toBeTruthy();
  });

  it('hides when asked, when done, and from viewers', () => {
    setup({});
    const view = render(<Shown />);
    fireEvent.click(view.getByRole('button', { name: 'Hide the setup steps' }));
    expect(hide).toHaveBeenCalled();
    cleanup();
    setup({}, true);
    expect(render(<Shown />).container.textContent).toBe('');
    cleanup();
    setup({ checks_on: true, decided: true });
    expect(render(<Shown />).container.textContent).toBe('');
    cleanup();
    setup({});
    as('viewer');
    expect(render(<Shown />).container.textContent).toBe('');
  });
});
