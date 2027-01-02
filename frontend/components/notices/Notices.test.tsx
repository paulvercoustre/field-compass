import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Notice } from './NoticeLine';
import Notices from './Notices';

const given = vi.hoisted(() => ({}) as Record<string, Notice | null>);
vi.mock('./useFormChangeNotice', () => ({ useFormChangeNotice: () => given.form ?? null }));
vi.mock('./useSetupNotice', () => ({ useSetupNotice: () => given.setup ?? null }));
vi.mock('./useVerifyEmailNotice', () => ({ useVerifyEmailNotice: () => given.email ?? null }));
vi.mock('./useAutomaticChecksNotice', () => ({ useAutomaticChecksNotice: () => given.checks ?? null }));
vi.mock('./useTestCopyNotice', () => ({ useTestCopyNotice: () => given.copy ?? null }));

const notice = (id: string): Notice => ({
  id,
  tone: 'next',
  text: `${id} in full`,
  short: id,
  actions: [],
  onDismiss: vi.fn(),
});
const texts = (container: HTMLElement) =>
  Array.from(container.querySelectorAll('p')).map((p) => p.lastElementChild?.textContent);

describe('Notices', () => {
  afterEach(() => {
    cleanup();
    Object.keys(given).forEach((key) => delete given[key]);
  });

  it('shows the most useful one, the rest when asked', () => {
    Object.assign(given, { email: notice('email'), setup: notice('setup'), form: notice('form') });
    const view = render(<Notices view="dashboard" aboutSurvey />);
    expect(texts(view.container)).toEqual(['form in full']);
    fireEvent.click(view.getByRole('button', { name: '2 more' }));
    expect(texts(view.container)).toEqual(['form in full', 'setup in full', 'email in full']);
    fireEvent.click(view.getByRole('button', { name: 'Fewer' }));
    expect(texts(view.container)).toHaveLength(1);
  });

  it('offers no more when there is one, and takes no room when there is none', () => {
    given.email = notice('email');
    const view = render(<Notices view="userSettings" aboutSurvey={false} />);
    expect(view.queryByRole('button', { name: /more/ })).toBeNull();
    given.email = null;
    view.rerender(<Notices view="userSettings" aboutSurvey={false} />);
    expect(view.getByRole('status').childElementCount).toBe(0);
  });

  it('keeps to what the page is about', () => {
    Object.assign(given, { form: notice('form'), setup: notice('setup'), checks: notice('checks') });
    const view = render(<Notices view="form" aboutSurvey />);
    expect(texts(view.container)).toEqual(['setup in full']);
    view.rerender(<Notices view="userSettings" aboutSurvey={false} />);
    expect(texts(view.container)).toEqual([]);
  });
});
