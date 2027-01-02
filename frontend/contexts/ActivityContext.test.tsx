import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getActivity } from '../services/activityApi';
import { ActivityProvider } from './ActivityContext';

const auth = { user: { user_id: 'u1' } };
vi.mock('./AuthContext', () => ({ useAuth: () => auth }));
vi.mock('./NavigationContext', () => ({ useNavigation: () => ({ navigate: vi.fn() }) }));
const survey = vi.hoisted(() => ({ selected: undefined as { survey_id: string } | undefined }));
vi.mock('./SurveyContext', () => ({ useSurvey: () => ({ selectedSurvey: survey.selected }) }));
vi.mock('../services/activityApi', async (original) => ({
  ...(await original<typeof import('../services/activityApi')>()),
  getActivity: vi.fn(),
}));

const answer = (active: boolean) => ({ runs: [], active, unread_notifications: 0 });

describe('ActivityProvider', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.mocked(getActivity).mockReset();
    survey.selected = undefined;
  });

  it('looks again within seconds as soon as one look finds something running', async () => {
    const asked = vi.mocked(getActivity).mockResolvedValueOnce(answer(true)).mockResolvedValue(answer(false));
    render(<ActivityProvider>{null}</ActivityProvider>);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(asked).toHaveBeenCalledTimes(1);

    await act(() => vi.advanceTimersByTimeAsync(4000));
    expect(asked).toHaveBeenCalledTimes(2);

    // Nothing runs any more: back to once a minute.
    await act(() => vi.advanceTimersByTimeAsync(59_000));
    expect(asked).toHaveBeenCalledTimes(2);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(asked).toHaveBeenCalledTimes(3);
  });

  it('looks when a survey is opened, keeping to one look at a time', async () => {
    const asked = vi.mocked(getActivity).mockResolvedValue(answer(false));
    const view = render(<ActivityProvider>{null}</ActivityProvider>);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(asked).toHaveBeenCalledTimes(1);

    survey.selected = { survey_id: 's1' };
    view.rerender(<ActivityProvider>{null}</ActivityProvider>);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(asked).toHaveBeenCalledTimes(2);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(asked).toHaveBeenCalledTimes(3);
  });
});
