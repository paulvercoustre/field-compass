import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import UserSettingsPage from './UserSettingsPage';

const auth = vi.hoisted(() => ({ user: { username: 'ana', email: 'ana@x.org', can_view_usage: true } }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => auth }));
vi.mock('../components/admin/UsageTab', () => ({ default: () => <p>Usage figures</p> }));
vi.mock('../components/settings/SignInMethodsSection', () => ({ default: () => null }));

const open = (tab: string) => {
  const onTabChange = vi.fn();
  const view = render(<UserSettingsPage requestedTab={{ tab, at: 1 }} onTabChange={onTabChange} />);
  return { view, onTabChange };
};

describe('UserSettingsPage', () => {
  afterEach(cleanup);

  it('opens App usage from its address, for the people who run the instance', () => {
    auth.user.can_view_usage = true;
    const { view, onTabChange } = open('usage');
    expect(view.getByText('Usage figures')).toBeTruthy();
    expect(onTabChange).toHaveBeenLastCalledWith('usage');
  });

  it('opens Profile at that address for everyone else', () => {
    auth.user.can_view_usage = false;
    const { view, onTabChange } = open('usage');
    expect(view.queryByText('Usage figures')).toBeNull();
    expect(onTabChange).toHaveBeenLastCalledWith('profile');
  });
});
