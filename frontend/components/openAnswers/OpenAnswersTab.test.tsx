import { cleanup, fireEvent, render, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as api from '../../services/openAnswersApi';
import { OpenAnswers } from '../../services/openAnswersApi';
import OpenAnswersTab from './OpenAnswersTab';

vi.mock('../../services/openAnswersApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../services/openAnswersApi')>()),
  getOpenAnswers: vi.fn(),
  saveOpenAnswers: vi.fn(),
  getAnswersIn: vi.fn(),
  chooseAnswersIn: vi.fn(),
}));
vi.mock('../../services/progressApi', () => ({ rerunAiChecks: vi.fn() }));
vi.mock('../../services/transcriptionApi', () => ({
  estimateTranscription: vi.fn(),
  sendTranscriptsToKobo: vi.fn(),
  transcribeNow: vi.fn(),
}));
vi.mock('../../services/translationApi', () => ({
  importKoboHistory: vi.fn(),
  sendTranslationsToKobo: vi.fn(),
  translateNow: vi.fn(),
}));
const trackRun = vi.fn();
vi.mock('../../contexts/ActivityContext', () => ({ useActivity: () => ({ trackRun, version: 0 }) }));
vi.mock('../ai/SurveyKeyPicker', () => ({ default: ({ use }: { use: string }) => <span>key picker: {use}</span> }));

const mocked = vi.mocked(api);

const question = (path: string, kind: 'text' | 'audio', on: boolean, extra: Partial<api.OpenQuestion> = {}) => ({
  path,
  name: path.split('/').pop()!,
  label: `${path} label`,
  kind,
  in_repeat: false,
  personal: false,
  transcribe: on && kind === 'audio',
  translate: on,
  review: on,
  ...extra,
});

const settings = (overrides: Partial<OpenAnswers> = {}): OpenAnswers => ({
  enabled: true,
  set_up: true,
  acknowledged: true,
  language: 'eng',
  recording_language: null,
  multiple_speakers: false,
  send_to_kobo: true,
  questions: [
    question('interview/story', 'audio', true),
    question('why', 'text', true),
    question('resp_name', 'text', false, { personal: true }),
  ],
  new_only_since: {},
  can_edit: true,
  viewer_is_owner: true,
  has_audio: true,
  languages: [
    { code: 'eng', name: 'English' },
    { code: 'fra', name: 'French' },
  ],
  form_languages: [],
  kobo_pause: null,
  transcription: {
    available: true,
    key: { source: 'operator', label: null, paused: null, viewer_is_owner: true },
    allowance: { limit_minutes: 120, used_minutes: 46, remaining_minutes: 74 },
    counts: { success: 12, in_progress: 0, failed: 0, from_kobo: 0, kobo: { unsent: 0, unsupported: 0 } },
  },
  translation: {
    available: true,
    key: { source: 'operator', label: null, paused: null, viewer_is_owner: true },
    allowance: { limit: 500, used: 210, remaining: 290 },
    counts: { success: 30, in_progress: 0, failed: 0, from_kobo: 0, kobo: { unsent: 0 } },
  },
  review: {
    available: true,
    key: { source: 'operator', label: null, paused: null, viewer_is_owner: true },
    allowance: { limit: 200, used: 120, remaining: 80 },
  },
  ...overrides,
});

const backlog = (): api.Backlog => ({
  transcribe: { count: 340, minutes: 210, left: 74, fits: false },
  translate: { count: 1380, left: 290, fits: false },
  review: { count: 0, left: 80, fits: true },
  submissions: 512,
  any: true,
  fits: false,
});

const renderTab = async (data: OpenAnswers) => {
  mocked.getOpenAnswers.mockResolvedValue(data);
  const view = render(<OpenAnswersTab surveyId="s1" />);
  await view.findByText(/Transcribe, translate and review|open question/);
  return view;
};

describe('OpenAnswersTab', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  it('lets the owner pick questions before consent and saving on first setup', async () => {
    const fresh = settings({
      enabled: false,
      set_up: false,
      acknowledged: false,
      questions: [
        question('interview/story', 'audio', true),
        question('why', 'text', true),
        question('resp_name', 'text', false, { personal: true }),
      ],
    });
    mocked.saveOpenAnswers.mockResolvedValue({
      settings: settings(),
      backlog: null,
      asked: false,
      run: null,
      blocked: null,
    });
    const view = await renderTab(fresh);

    expect(view.getByText('This form has 1 recorded and 2 typed open questions')).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Turn it on…' }));
    // Opens the editable question list first, without saving or showing consent yet.
    expect(mocked.saveOpenAnswers).not.toHaveBeenCalled();
    expect(view.queryByRole('dialog')).toBeNull();
    // Adjust a question before saving.
    fireEvent.click(view.getByLabelText('why label'));
    fireEvent.click(view.getByRole('button', { name: 'Save' }));

    const dialog = view.getByRole('dialog');
    expect(within(dialog).getByText(/personal information \(PII\)/)).toBeTruthy();
    const turnOn = within(dialog).getByRole('button', { name: 'Turn on' }) as HTMLButtonElement;
    expect(turnOn.disabled).toBe(true);
    fireEvent.click(within(dialog).getByRole('checkbox'));
    fireEvent.click(turnOn);

    await waitFor(() => expect(mocked.saveOpenAnswers).toHaveBeenCalled());
    const [, input] = mocked.saveOpenAnswers.mock.calls[0];
    expect(input.enabled).toBe(true);
    expect(input.acknowledge).toBe(true);
    expect(input.send_to_kobo).toBe(true);
    expect(input.questions.find((q) => q.path === 'resp_name')).toMatchObject({ translate: false, review: false });
    expect(input.questions.find((q) => q.path === 'why')).toMatchObject({ translate: false, review: false });
    expect(input.questions.find((q) => q.path === 'interview/story')).toMatchObject({
      transcribe: true,
      translate: true,
      review: true,
    });
  });

  it('shows what happens to each question, and leaves personal information out', async () => {
    const view = await renderTab(settings());

    expect(view.getAllByText('English').length).toBeGreaterThan(0);
    // Twice: beside the question, and under it on a phone.
    expect(view.getAllByText('Left out: personal information (PII)')).toHaveLength(2);
    expect(view.getByText(/12 recordings transcribed · 30 answers translated/)).toBeTruthy();
    expect(view.getByText('Save transcripts and translations in Kobo too')).toBeTruthy();
    expect(view.queryByText(/Like your decisions/)).toBeNull();
  });

  it('asks about the answers already in before saving, and lets the owner go back without saving', async () => {
    mocked.saveOpenAnswers
      .mockResolvedValueOnce({
        settings: settings(),
        backlog: backlog(),
        asked: true,
        run: null,
        blocked: null,
      })
      .mockResolvedValueOnce({
        settings: settings(),
        backlog: backlog(),
        asked: true,
        run: null,
        blocked: null,
      })
      .mockResolvedValueOnce({
        settings: settings({ new_only_since: { transcribe: 'x' } }),
        backlog: backlog(),
        asked: false,
        run: null,
        blocked: null,
      });
    const view = await renderTab(settings());

    fireEvent.click(view.getByLabelText('why label'));
    fireEvent.click(view.getByRole('button', { name: 'Save' }));

    const dialog = await view.findByRole('dialog');
    expect(within(dialog).getByText('Do the 512 submissions already in too?')).toBeTruthy();
    expect(within(dialog).getByText('Transcribe 340 recordings')).toBeTruthy();
    expect(within(dialog).getByText('Translate 1,380 answers')).toBeTruthy();
    expect(within(dialog).getByText(/more than this month’s included usage/)).toBeTruthy();

    // Going back closes the dialog without saving and keeps the draft.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Back to questions' }));
    expect(view.queryByRole('dialog')).toBeNull();
    expect(mocked.saveOpenAnswers).toHaveBeenCalledTimes(1);
    expect((view.getByLabelText('why label') as HTMLInputElement).checked).toBe(false);

    // Save again and choose "Only new answers".
    fireEvent.click(view.getByRole('button', { name: 'Save' }));
    const dialog2 = await view.findByRole('dialog');
    fireEvent.click(within(dialog2).getByRole('button', { name: 'Only new answers' }));

    await waitFor(() => expect(mocked.saveOpenAnswers).toHaveBeenCalledTimes(3));
    const [, finalInput] = mocked.saveOpenAnswers.mock.calls[2];
    expect(finalInput.answers_in).toBe('new_only');
    expect(finalInput.questions.find((q) => q.path === 'why')).toMatchObject({ translate: false, review: false });
    expect(mocked.chooseAnswersIn).not.toHaveBeenCalled();
  });

  it('toggling on updates the draft so questions can be chosen before saving', async () => {
    const off = settings({
      enabled: false,
      set_up: true,
      acknowledged: true,
      questions: [
        question('interview/story', 'audio', false),
        question('why', 'text', false),
        question('resp_name', 'text', false, { personal: true }),
      ],
    });
    const view = await renderTab(off);

    fireEvent.click(view.getByRole('switch', { name: 'Transcribe, translate and review open answers' }));
    expect(mocked.saveOpenAnswers).not.toHaveBeenCalled();
    expect((view.getByLabelText('interview/story label') as HTMLInputElement).checked).toBe(true);
    expect((view.getByLabelText('resp_name label') as HTMLInputElement).checked).toBe(false);
    expect(view.getByRole('button', { name: 'Save' })).toBeTruthy();
  });

  it('just does the answers already in when they fit, and says so', async () => {
    const run = { run_id: 'r1' } as never;
    mocked.saveOpenAnswers.mockResolvedValue({ settings: settings(), backlog: null, asked: false, run, blocked: null });
    const view = await renderTab(settings());

    fireEvent.change(view.getByLabelText('Your team reads'), { target: { value: 'fra' } });
    fireEvent.click(view.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(trackRun).toHaveBeenCalledWith(run));
    expect(view.getByText(/answers already in are being done too/)).toBeTruthy();
    expect(mocked.saveOpenAnswers.mock.calls[0][1].language).toBe('fra');
  });

  it('adjusts one step of one question', async () => {
    mocked.saveOpenAnswers.mockResolvedValue({
      settings: settings(),
      backlog: null,
      asked: false,
      run: null,
      blocked: null,
    });
    const view = await renderTab(settings());

    fireEvent.click(view.getByRole('button', { name: 'Adjust per question' }));
    fireEvent.click(view.getByLabelText('AI review: why label'));
    fireEvent.click(view.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(mocked.saveOpenAnswers).toHaveBeenCalled());
    expect(mocked.saveOpenAnswers.mock.calls[0][1].questions.find((q) => q.path === 'why')).toMatchObject({
      translate: true,
      review: false,
    });
  });

  it('reviews a recording only with its transcript', async () => {
    mocked.saveOpenAnswers.mockResolvedValue({
      settings: settings(),
      backlog: null,
      asked: false,
      run: null,
      blocked: null,
    });
    const view = await renderTab(settings());

    fireEvent.click(view.getByRole('button', { name: 'Adjust per question' }));
    fireEvent.click(view.getByLabelText('Transcribe: interview/story label'));
    const review = view.getByLabelText('AI review: interview/story label') as HTMLInputElement;
    expect(review.checked).toBe(false);
    expect(review.disabled).toBe(true);
    fireEvent.click(view.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(mocked.saveOpenAnswers).toHaveBeenCalled());
    expect(mocked.saveOpenAnswers.mock.calls[0][1].questions.find((q) => q.path === 'interview/story')).toMatchObject({
      transcribe: false,
      review: false,
    });
  });

  it('lets the owner choose the keys, under More options', async () => {
    const view = await renderTab(settings());
    fireEvent.click(view.getByRole('button', { name: 'More options' }));
    expect(view.getByText('key picker: transcription')).toBeTruthy();
    expect(view.getByText('key picker: review')).toBeTruthy();
  });

  it('keeps the keys to the owner: they would be spent on the owner’s behalf', async () => {
    const view = await renderTab(settings({ viewer_is_owner: false }));
    fireEvent.click(view.getByRole('button', { name: 'More options' }));
    expect(view.queryByText('key picker: review')).toBeNull();
  });

  it('is read-only for someone who can’t edit', async () => {
    const view = await renderTab(settings({ can_edit: false }));
    expect((view.getByLabelText('why label') as HTMLInputElement).disabled).toBe(true);
    expect(view.queryByRole('button', { name: 'More' })).toBeNull();
    expect(view.queryByRole('button', { name: 'Save' })).toBeNull();
  });

  it('never ticks recordings asking for personal information with All', async () => {
    const view = await renderTab(
      settings({
        questions: [
          question('story', 'audio', false),
          question('market', 'audio', false),
          question('resp_voice', 'audio', false, { personal: true }),
        ],
      })
    );
    const transcribed = (path: string) =>
      (view.getByLabelText(`Transcribe: ${path} label`) as HTMLInputElement).checked;
    const column = () => within(view.getByRole('columnheader', { name: /^Transcribe/ }));

    fireEvent.click(view.getByRole('button', { name: 'Adjust per question' }));
    fireEvent.click(column().getByRole('button', { name: 'All' }));
    expect(['story', 'market', 'resp_voice'].map(transcribed)).toEqual([true, true, false]);

    // Every one it can tick is ticked: it now clears the column, one ticked by hand included.
    fireEvent.click(view.getByLabelText('Transcribe: resp_voice label'));
    fireEvent.click(column().getByRole('button', { name: 'None' }));
    expect(['story', 'market', 'resp_voice'].map(transcribed)).toEqual([false, false, false]);
  });

  it('supports Unselect all and Select all while keeping PII excluded', async () => {
    const view = await renderTab(settings());

    fireEvent.click(view.getByRole('button', { name: 'Unselect all' }));
    expect((view.getByLabelText('interview/story label') as HTMLInputElement).checked).toBe(false);
    expect((view.getByLabelText('why label') as HTMLInputElement).checked).toBe(false);
    expect((view.getByLabelText('resp_name label') as HTMLInputElement).checked).toBe(false);

    fireEvent.click(view.getByRole('button', { name: 'Select all' }));
    expect((view.getByLabelText('interview/story label') as HTMLInputElement).checked).toBe(true);
    expect((view.getByLabelText('why label') as HTMLInputElement).checked).toBe(true);
    expect((view.getByLabelText('resp_name label') as HTMLInputElement).checked).toBe(false);
  });
});
