import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Notice } from '../notices/NoticeLine';
import NotificationBell from './NotificationBell';

const given = vi.hoisted(() => ({ notices: [] as Notice[], unread: 0 }));
vi.mock('../notices/useNotices', () => ({ useNotices: () => given.notices }));
vi.mock('../../contexts/ActivityContext', () => ({
  useActivity: () => ({ unread: given.unread, refresh: vi.fn(), navigate: vi.fn() }),
}));
vi.mock('../../services/activityApi', () => ({
  getNotifications: () => Promise.resolve({ notifications: [], unread: 0 }),
  markNotificationsRead: vi.fn(),
}));

const notice = (id: string, over: Partial<Notice> = {}): Notice => ({
  id,
  tone: 'next',
  text: id,
  actions: [],
  onDismiss: vi.fn(),
  ...over,
});

describe('NotificationBell', () => {
  afterEach(cleanup);

  it('counts what is to do with what is unread, and lists it first', async () => {
    given.notices = [notice('Form changed'), notice('Step 3 of 4')];
    given.unread = 1;
    render(<NotificationBell />);
    const bell = screen.getByRole('button', { name: 'Notifications, 2 to do, 1 unread' });
    expect(bell.textContent).toBe('3');
    fireEvent.click(bell);
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Form changed', 'Step 3 of 4']);
    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss' })[0]);
    expect(given.notices[0].onDismiss).toHaveBeenCalled();
  });

  it('closes behind an action that opens a page, and stays for one that does not', () => {
    const go = vi.fn();
    const resend = vi.fn();
    given.notices = [
      notice('email', { actions: [{ label: 'Resend', onClick: resend }] }),
      notice('step', { actions: [{ label: 'Review one', onClick: go, leads: true }] }),
    ];
    render(<NotificationBell />);
    fireEvent.click(screen.getByRole('button', { name: /^Notifications/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Resend' }));
    expect(resend).toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Review one' }));
    expect(go).toHaveBeenCalled();
    expect(screen.queryByText('To do and news')).toBeNull();
  });

  it('says so when there is nothing at all', async () => {
    given.notices = [];
    given.unread = 0;
    render(<NotificationBell />);
    fireEvent.click(screen.getByRole('button', { name: 'Notifications' }));
    expect(await screen.findByText(/No notifications yet/)).toBeTruthy();
  });
});
