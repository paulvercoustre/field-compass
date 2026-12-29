import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as api from '../../services/suggestedChecksApi';
import SuggestedChecks from './SuggestedChecks';

vi.mock('../../services/suggestedChecksApi', () => ({
  getSuggestedChecks: vi.fn(),
  applySuggestedChecks: vi.fn(),
  undoSuggestedChecks: vi.fn(),
  skipSuggestedChecks: vi.fn(),
}));

const check = (key: string, title: string, flagged: number, ticked = true): api.SuggestedCheck => ({
  key,
  title,
  why: `Why ${title}.`,
  setting: `Setting ${title}`,
  settings: {},
  rules: [],
  flagged,
  ticked,
});

const found: api.SuggestedChecks = {
  submissions: 120,
  truncated: false,
  checks_on: false,
  skipped: false,
  turned_on: null,
  suggestions: [
    check('duration_too_short', 'Interview too short', 4),
    check('dk_percentage_high', 'Too many “don’t know”', 18, false),
    check('interview_on_weekend', 'Interview on a weekend', 2),
  ],
};

const change: api.SuggestedChecksChange = { skipped: false, turned_on: null, config_data: {} };

const props = (overrides: Partial<React.ComponentProps<typeof SuggestedChecks>> = {}) => ({
  surveyId: 's1',
  canEdit: true,
  checksOn: false,
  state: { skipped: false, turned_on: null },
  assistantAllowed: true,
  onDescribe: vi.fn(),
  onUseAssistant: vi.fn(),
  onChanged: vi.fn(),
  onError: vi.fn(),
  ...overrides,
});

describe('SuggestedChecks', () => {
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('lists what each would flag, ticked unless over a tenth, and turns the ticked ones on', async () => {
    vi.mocked(api.getSuggestedChecks).mockResolvedValue(found);
    vi.mocked(api.applySuggestedChecks).mockResolvedValue(change);
    const p = props();
    const view = render(<SuggestedChecks {...p} />);

    const short = (await view.findByLabelText('Interview too short')) as HTMLInputElement;
    expect(short.checked).toBe(true);
    expect((view.getByLabelText('Too many “don’t know”') as HTMLInputElement).checked).toBe(false);
    expect(view.getByText('Why Interview too short.')).toBeTruthy();
    expect(view.getAllByText('18 of 120 (15%)').length).toBeGreaterThan(0);

    fireEvent.click(view.getByLabelText('Interview on a weekend'));
    fireEvent.click(view.getByRole('button', { name: 'Turn on 1 check' }));
    await waitFor(() => expect(api.applySuggestedChecks).toHaveBeenCalledWith('s1', ['duration_too_short']));
    expect(p.onChanged).toHaveBeenCalledWith(change);
  });

  it('remembers Skip for now, and shows the suggestions again when asked', async () => {
    vi.mocked(api.getSuggestedChecks).mockResolvedValue(found);
    vi.mocked(api.skipSuggestedChecks).mockResolvedValue({ ...change, skipped: true });
    const p = props();
    const view = render(<SuggestedChecks {...p} />);
    fireEvent.click(await view.findByRole('button', { name: 'Skip for now' }));
    await waitFor(() => expect(api.skipSuggestedChecks).toHaveBeenCalledWith('s1'));
    expect(p.onChanged).toHaveBeenCalled();

    cleanup();
    vi.mocked(api.getSuggestedChecks).mockClear();
    const skipped = render(<SuggestedChecks {...props({ state: { skipped: true, turned_on: null } })} />);
    expect(skipped.getByText('No checks are on, so every submission looks clean.')).toBeTruthy();
    expect(api.getSuggestedChecks).not.toHaveBeenCalled();
    fireEvent.click(skipped.getByRole('button', { name: 'Show suggested checks' }));
    expect(await skipped.findByLabelText('Interview too short')).toBeTruthy();
  });

  it('after a turn-on, lists what it turned on and what each flagged, with Undo', async () => {
    vi.mocked(api.undoSuggestedChecks).mockResolvedValue(change);
    const turnedOn: api.TurnedOn = {
      at: '2026-12-13T10:00:00Z',
      automatic: true,
      by: null,
      submissions: 120,
      checks: [{ key: 'duration_too_short', title: 'Interview too short', setting: 'Under 15 minutes', flagged: 4 }],
    };
    const p = props({ checksOn: true, state: { skipped: false, turned_on: turnedOn } });
    const view = render(<SuggestedChecks {...p} />);
    expect(view.getByRole('heading', { name: 'We turned on 1 check' })).toBeTruthy();
    expect(view.getByText(/with limits read from your first 120 submissions/)).toBeTruthy();
    expect(view.getByText('flagged 4 of 120')).toBeTruthy();
    expect(api.getSuggestedChecks).not.toHaveBeenCalled();

    fireEvent.click(view.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(api.undoSuggestedChecks).toHaveBeenCalledWith('s1'));
    expect(p.onChanged).toHaveBeenCalledWith(change);
  });

  it('offers to describe a check or use an assistant, the latter only when allowed', async () => {
    vi.mocked(api.getSuggestedChecks).mockResolvedValue({ ...found, suggestions: [] });
    const p = props({ assistantAllowed: false });
    const view = render(<SuggestedChecks {...p} />);
    fireEvent.click(view.getByRole('button', { name: 'Describe a check' }));
    expect(p.onDescribe).toHaveBeenCalled();
    expect(view.queryByRole('button', { name: 'Use Claude, ChatGPT or Gemini' })).toBeNull();
    expect(await view.findByText(/Nothing more to suggest/)).toBeTruthy();
  });

  it('shows viewers nothing, and reads nothing for them', () => {
    const view = render(<SuggestedChecks {...props({ canEdit: false })} />);
    expect(view.container.textContent).toBe('');
    expect(api.getSuggestedChecks).not.toHaveBeenCalled();
  });
});
