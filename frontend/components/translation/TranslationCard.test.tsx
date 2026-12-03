import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getTranslationOverview, translateNow, TranslationOverview } from '../../services/translationApi';
import TranslationCard from './TranslationCard';

vi.mock('../../contexts/ActivityContext', () => ({
  useActivity: () => ({ trackRun: vi.fn(), setPanelOpen: vi.fn(), navigate: vi.fn(), version: 0 }),
}));
vi.mock('../../services/translationApi', () => ({
  getTranslationOverview: vi.fn(),
  translateNow: vi.fn(),
  importKoboHistory: vi.fn(),
  saveTranslationSettings: vi.fn(),
  sendTranslationsToKobo: vi.fn(),
}));

const overview = (counts: Partial<TranslationOverview['counts']> = {}): TranslationOverview => ({
  available: true,
  key: { source: 'own', label: 'Anthropic (Claude)', model: null, paused: null, viewer_is_owner: false },
  settings: { enabled: true, language: 'eng', questions: ['interview/story'], send_to_kobo: true },
  questions: [
    { path: 'interview/story', name: 'story', label: 'Story', kind: 'audio', in_repeat: false, transcribed: true },
  ],
  languages: [{ code: 'eng', name: 'English' }] as TranslationOverview['languages'],
  included_per_month: 0,
  allowance: null,
  kobo_pause: null,
  counts: {
    success: 1200,
    in_progress: 0,
    failed: 0,
    not_run: 0,
    skipped: 0,
    from_kobo: 397,
    missing: 0,
    out_of_date: 0,
    kobo: { sent: 1200, edited_in_kobo: 0, failed: 0, unsupported: 0, pending: 0, unsent: 0 },
    ...counts,
  },
  can_edit: true,
});

const openDialog = async () => {
  const view = render(<TranslationCard surveyId="s1" />);
  fireEvent.click(await view.findByRole('button', { name: 'Translate all again' }));
  return view;
};

beforeEach(() => {
  vi.mocked(translateNow).mockResolvedValue({ run_id: 'r1' } as Awaited<ReturnType<typeof translateNow>>);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Translate all again', () => {
  it('keeps the translations from Kobo unless asked', async () => {
    vi.mocked(getTranslationOverview).mockResolvedValue(overview());
    const view = await openDialog();
    const include = view.getByRole('checkbox', { name: /Also translate again the 397 translations from Kobo/ });
    expect((include as HTMLInputElement).checked).toBe(false);
    expect(view.getByText(/About 1,200 answers are sent/)).toBeTruthy();

    fireEvent.click(view.getAllByRole('button', { name: 'Translate all again' }).at(-1)!);
    await waitFor(() => expect(translateNow).toHaveBeenCalledWith('s1', 'all', { includeKobo: false }));
  });

  it('translates every answer again, Kobo’s too, when asked', async () => {
    vi.mocked(getTranslationOverview).mockResolvedValue(overview());
    const view = await openDialog();
    fireEvent.click(view.getByRole('checkbox', { name: /translations from Kobo/ }));
    expect(view.getByText(/About 1,597 answers are sent/)).toBeTruthy();
    expect(view.container.ownerDocument.body.textContent).toContain('Ours replace them in Kobo');

    fireEvent.click(view.getAllByRole('button', { name: 'Translate all again' }).at(-1)!);
    await waitFor(() => expect(translateNow).toHaveBeenCalledWith('s1', 'all', { includeKobo: true }));
  });

  it('points to the out-of-date button by its name, only when there are some', async () => {
    vi.mocked(getTranslationOverview).mockResolvedValue(overview({ out_of_date: 12 }));
    const view = await openDialog();
    const body = () => view.container.ownerDocument.body.textContent ?? '';
    expect(body()).toContain('use “Translate 12 again” instead');
    fireEvent.click(view.getByRole('checkbox', { name: /translations from Kobo/ }));
    expect(body()).not.toContain('use “Translate 12 again” instead');
  });
});
