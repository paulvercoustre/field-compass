import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { KoboToolData } from '../../types';
import CustomChecks from './CustomChecks';

const navigate = vi.hoisted(() => vi.fn());
vi.mock('../../contexts/NavigationContext', () => ({ useNavigation: () => ({ navigate }) }));

const form = { survey: [], choices: [], variableMap: new Map() } as unknown as KoboToolData;

const checks = (props: Partial<React.ComponentProps<typeof CustomChecks>> = {}) => (
  <CustomChecks
    surveyId="s1"
    surveyName="Household 2026"
    checks={[]}
    isLoading={false}
    canEdit
    assistantAllowed
    koboToolData={form}
    onSave={vi.fn()}
    onSetActive={vi.fn()}
    onDelete={vi.fn()}
    onAddMany={vi.fn()}
    {...props}
  />
);

const invitation = () => screen.queryByRole('button', { name: 'Use Claude, ChatGPT or Gemini' });

describe('CustomChecks, with your own assistant', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('says what it sees, what to ask about this survey, and where to connect it', () => {
    render(checks());
    fireEvent.click(invitation()!);

    expect(screen.getByText(/never whole submissions/)).toBeTruthy();
    expect(screen.getByText(/“Household 2026”/)).toBeTruthy();

    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    fireEvent.click(screen.getByRole('button', { name: 'Open in Claude' }));
    expect(new URL(String(open.mock.calls[0][0])).searchParams.get('q')).toContain('(survey ID: s1)');

    fireEvent.click(screen.getByRole('button', { name: 'Show me how' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'userSettings', tab: 'ai' });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByText(/never whole submissions/)).toBeNull();
    expect(invitation()).toBeTruthy();
  });

  it('keeps quiet where the owner turned assistants off, even with the panel open', () => {
    const { rerender } = render(checks());
    fireEvent.click(invitation()!);
    rerender(checks({ assistantAllowed: false }));
    expect(screen.queryByText(/never whole submissions/)).toBeNull();
    expect(invitation()).toBeNull();
    // The rest of the buttons are back.
    expect(screen.getByRole('button', { name: /Add check/ })).toBeTruthy();
  });

  it('is only for people who can add checks', () => {
    render(checks({ canEdit: false }));
    expect(invitation()).toBeNull();
  });
});
