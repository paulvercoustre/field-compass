import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useSurvey } from '../../contexts/SurveyContext';
import { getKoboUpdates, KoboUpdates, RunSummary } from '../../services/activityApi';
import { KoboUpdatesState, noSubmissionsYet, UpdateNotices, UpdateStatus, useKoboUpdates } from './UpdateStatus';

const activity = vi.hoisted(() => ({ run: null as Partial<RunSummary> | null, startPull: vi.fn() }));
const navigate = vi.hoisted(() => vi.fn());

vi.mock('../../contexts/SurveyContext', () => ({ useSurvey: vi.fn() }));
vi.mock('../../contexts/ActivityContext', () => ({
  useActivity: () => ({ startPull: activity.startPull, latestRunFor: () => activity.run }),
}));
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));
vi.mock('../../services/activityApi', () => ({ getKoboUpdates: vi.fn() }));

const Harness = () => {
  const updates = useKoboUpdates();
  return (
    <>
      <UpdateStatus updates={updates} />
      <UpdateNotices updates={updates} />
    </>
  );
};

const hoursAgo = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();

const as = (permission: string) =>
  vi.mocked(useSurvey).mockReturnValue({
    selectedSurvey: { survey_id: 's1', permission },
  } as unknown as ReturnType<typeof useSurvey>);

const updates = (status: Partial<KoboUpdates>) =>
  vi.mocked(getKoboUpdates).mockResolvedValue({
    automatic: true,
    enabled: true,
    can_change: false,
    checked_at: null,
    next_at: null,
    failing: null,
    stopped: null,
    ...status,
  });

describe('UpdateStatus', () => {
  beforeEach(() => {
    activity.run = null;
    navigate.mockReset();
  });
  afterEach(cleanup);

  it('says when the data last came from Kobo, and offers a refresh for now', async () => {
    as('editor');
    updates({ checked_at: hoursAgo(3) });
    const view = render(<Harness />);
    await waitFor(() => expect(view.getByText('Updated 3 h ago')).toBeTruthy());
    fireEvent.click(view.getByRole('button', { name: 'Refresh from Kobo now' }));
    expect(activity.startPull).toHaveBeenCalledWith('s1');
  });

  it('shows viewers when, without a refresh they can’t use', async () => {
    as('viewer');
    updates({});
    const view = render(<Harness />);
    await waitFor(() => expect(view.getByText('Not updated from Kobo yet')).toBeTruthy());
    expect(view.queryByRole('button', { name: /Refresh from Kobo/ })).toBeNull();
  });

  it('has nothing to say or refresh on a sample survey', async () => {
    vi.mocked(useSurvey).mockReturnValue({
      selectedSurvey: { survey_id: 's1', permission: 'owner', is_sample: true },
    } as unknown as ReturnType<typeof useSurvey>);
    updates({});
    const view = render(<Harness />);
    await waitFor(() => expect(getKoboUpdates).toHaveBeenCalled());
    expect(view.queryByText('Not updated from Kobo yet')).toBeNull();
    expect(view.queryByRole('button', { name: /Refresh from Kobo/ })).toBeNull();
  });

  it('shows an update under way, automatic ones included', async () => {
    as('editor');
    activity.run = { status: 'running', stage: 'fetching', automatic: true };
    updates({ checked_at: hoursAgo(1) });
    const view = render(<Harness />);
    expect(view.getByText('Updating from Kobo…')).toBeTruthy();
    expect((view.getByRole('button', { name: 'Updating from Kobo' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('says when the submissions are checked again after a change to the checks', async () => {
    as('editor');
    activity.run = {
      kind: 'recheck',
      status: 'running',
      stage: 'checking',
      recheck: { total: 512, processed: 100, validated: 100, needs_review: 3 },
    };
    updates({ checked_at: hoursAgo(1) });
    const view = render(<Harness />);
    expect(view.getByText('Re-checking 512 submissions…')).toBeTruthy();
    const refresh = view.getByRole('button', { name: /Re-checking the submissions/ }) as HTMLButtonElement;
    expect(refresh.disabled).toBe(true);
  });

  it('says why automatic updates stopped, and where to fix it', async () => {
    as('owner');
    updates({
      checked_at: hoursAgo(30),
      stopped: { reason: 'kobo_auth', text: 'Kobo refused your API key.', action: 'open_kobo_settings' },
    });
    const view = render(<Harness />);
    await waitFor(() => expect(view.getByText('Automatic updates stopped')).toBeTruthy());
    expect(view.getByText(/Kobo refused your API key/)).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Open Kobo connection' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'userSettings', tab: 'kobo' });
  });

  it('flags a failed try quietly, while Field Compass keeps trying', async () => {
    as('editor');
    updates({ checked_at: hoursAgo(2), failing: 'Kobo had a problem answering.' });
    const view = render(<Harness />);
    await waitFor(() => expect(view.getByRole('img', { name: /The last update failed/ })).toBeTruthy());
    expect(view.queryByText(/Automatic updates from Kobo have stopped/)).toBeNull();
  });
});

describe('noSubmissionsYet', () => {
  const state = (pulling: boolean, status?: Partial<KoboUpdates>) =>
    ({
      pulling,
      status: status && { automatic: true, enabled: true, checked_at: null, stopped: null, ...status },
    }) as unknown as KoboUpdatesState;

  it('says what is happening, never which button to press', () => {
    expect(noSubmissionsYet(state(true))).toBe('Getting your submissions from Kobo…');
    expect(noSubmissionsYet(state(false, {}))).toMatch(/by themselves, in a few minutes/);
    expect(noSubmissionsYet(state(false, { checked_at: hoursAgo(1) }))).toMatch(/show up here by themselves/);
    expect(noSubmissionsYet(state(false, { automatic: false, checked_at: hoursAgo(1) }))).toMatch(/Refresh/);
    expect(noSubmissionsYet(state(false, { automatic: false }))).toMatch(/refresh to get them/);
    expect(noSubmissionsYet(state(false, { stopped: { reason: 'no_key', text: '', action: null } }))).toMatch(
      /stopped/
    );
  });
});
