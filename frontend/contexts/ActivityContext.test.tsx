import { act, cleanup, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getActivity } from '../services/activityApi';
import { ActivityProvider } from './ActivityContext';

const auth = { user: { user_id: 'u1' } };
vi.mock('./AuthContext', () => ({ useAuth: () => auth }));
vi.mock('./NavigationContext', () => ({ useNavigation: () => ({ navigate: vi.fn() }) }));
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
});
