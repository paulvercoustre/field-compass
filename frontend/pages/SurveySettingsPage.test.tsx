import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as progressApi from '../services/progressApi';
import type { SurveyConfig } from '../services/progressApi';
import SurveySettingsPage from './SurveySettingsPage';

vi.mock('../services/progressApi', () => ({
  getSurveyConfig: vi.fn(),
  updateSurvey: vi.fn(),
  deleteSurvey: vi.fn(),
  rerunAiChecks: vi.fn(),
  getValidationRules: vi.fn(async () => []),
  createValidationRule: vi.fn(),
  updateValidationRule: vi.fn(),
  deleteValidationRule: vi.fn(),
}));
vi.mock('../services/api', () => ({ getKoboProjectForm: vi.fn() }));
vi.mock('../services/suggestedChecksApi', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../services/suggestedChecksApi')>()),
  getSuggestedChecks: vi.fn(async () => ({
    submissions: 40,
    truncated: false,
    checks_on: false,
    skipped: false,
    turned_on: null,
    suggestions: [
      {
        key: 'duration_too_short',
        title: 'Interview too short',
        why: 'Most take 38 to 55 minutes. One under 10 minutes was probably rushed.',
        setting: 'Under 10 minutes',
        settings: { global_parameters: { min_survey_duration_minutes: 10 } },
        rules: [],
        flagged: 1,
        ticked: true,
      },
    ],
  })),
}));
const surveyContext = vi.hoisted(() => ({
  selectedSurvey: {
    survey_id: 's1',
    survey_name: 'Household 2026',
    kobo_asset_id: 'aHousehold2026',
    permission: 'owner',
    is_owner: true,
  } as Record<string, unknown>,
}));
vi.mock('../contexts/SurveyContext', () => ({
  useSurvey: () => ({
    selectedSurvey: surveyContext.selectedSurvey,
    refreshSurveys: vi.fn(),
    setSelectedSurvey: vi.fn(),
  }),
}));
// Cards that fetch their own data; not what these tests are about.
vi.mock('../components/openAnswers/OpenAnswersTab', () => ({ default: () => <p>Open answers tab</p> }));
vi.mock('../components/settings/KoboUpdatesSection', () => ({ default: () => null }));
vi.mock('../contexts/ActivityContext', () => ({ useActivity: () => ({ trackRun: vi.fn() }) }));
vi.mock('../components/ai/SurveyKeyPicker', () => ({
  default: ({ use }: { use: string }) => <span>key picker: {use}</span>,
}));
vi.mock('../services/formChangesApi', () => ({ syncFormAndHistory: vi.fn(async () => ({})) }));
vi.mock('../components/ui/KoboProjectPicker', () => ({ default: () => null }));

const api = vi.mocked(progressApi);

const config = (survey_name: string): SurveyConfig =>
  ({
    survey_id: 's1',
    survey_name,
    kobo_asset_id: 'aHousehold2026',
    config_data: { global_parameters: {}, quality_checks: {}, core_identifiers: { uuid: '_uuid' } },
  }) as unknown as SurveyConfig;

const renderPage = async () => {
  const view = render(<SurveySettingsPage />);
  await waitFor(() => expect(view.getByDisplayValue('Household 2026')).toBeTruthy());
  return view;
};

describe('SurveySettingsPage survey profile', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getSurveyConfig.mockResolvedValue(config('Household 2026'));
  });
  afterEach(cleanup);

  it('saves only once the name changes, and sends the new name', async () => {
    api.updateSurvey.mockImplementation(async (_id, update) => config(update.survey_name ?? ''));
    const view = await renderPage();
    expect(view.queryByRole('button', { name: 'Save changes' })).toBeNull();

    fireEvent.change(view.getByDisplayValue('Household 2026'), { target: { value: 'Household 2026, round 2' } });
    fireEvent.click(view.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(api.updateSurvey).toHaveBeenCalled());
    expect(api.updateSurvey.mock.calls[0][1]).toMatchObject({ survey_name: 'Household 2026, round 2' });
    await waitFor(() => expect(view.queryByRole('button', { name: 'Save changes' })).toBeNull());
    expect(view.getByDisplayValue('Household 2026, round 2')).toBeTruthy();
  });

  it('cancelling puts the saved name back without saving', async () => {
    const view = await renderPage();

    fireEvent.change(view.getByDisplayValue('Household 2026'), { target: { value: 'Typo' } });
    fireEvent.click(view.getByRole('button', { name: 'Cancel' }));

    expect(view.getByDisplayValue('Household 2026')).toBeTruthy();
    expect(view.queryByRole('button', { name: 'Save changes' })).toBeNull();
    expect(api.updateSurvey).not.toHaveBeenCalled();
  });

  it('keeps the edit and shows the error when the save fails', async () => {
    api.updateSurvey.mockRejectedValue(new Error('Survey name already taken'));
    const view = await renderPage();

    fireEvent.change(view.getByDisplayValue('Household 2026'), { target: { value: 'Duplicate' } });
    fireEvent.click(view.getByRole('button', { name: 'Save changes' }));

    await waitFor(() => expect(view.getAllByText('Survey name already taken').length).toBeGreaterThan(0));
    expect(view.getByDisplayValue('Duplicate')).toBeTruthy();
    expect(view.getByRole('button', { name: 'Save changes' })).toBeTruthy();
  });
});

describe('SurveySettingsPage, open answers', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getSurveyConfig.mockResolvedValue(config('Household 2026'));
  });
  afterEach(cleanup);

  it('sets up transcription, translation and AI review in one tab', async () => {
    const view = await renderPage();
    expect(view.queryByRole('button', { name: 'Audio transcription' })).toBeNull();
    expect(view.queryByRole('button', { name: 'Translation' })).toBeNull();
    fireEvent.click(view.getByRole('button', { name: 'Open answers' }));
    expect(view.getByText('Open answers tab')).toBeTruthy();
  });

  it('no longer has the AI review under Quality checks', async () => {
    const view = await renderPage();
    fireEvent.click(view.getByRole('button', { name: 'Quality checks' }));
    expect(view.queryByText('key picker: review')).toBeNull();
  });
});

describe('SurveySettingsPage, writing checks with Claude or ChatGPT', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  const invitation = async (mcp_access_enabled?: boolean) => {
    const saved = config('Household 2026');
    api.getSurveyConfig.mockResolvedValue({ ...saved, config_data: { ...saved.config_data, mcp_access_enabled } });
    const view = await renderPage();
    fireEvent.click(view.getByRole('button', { name: 'Quality checks' }));
    await view.findByRole('heading', { name: 'Turn on checks' });
    return view.queryAllByRole('button', { name: 'Use Claude, ChatGPT or Gemini' });
  };

  // In Custom checks, and beside the suggested checks while none is on.
  it('is offered by default', async () => expect(await invitation()).toHaveLength(2));

  it('is not offered where the owner turned assistants off', async () =>
    expect(await invitation(false)).toHaveLength(0));
});

describe('SurveySettingsPage, while no check is on', () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(cleanup);

  it('opens with the suggested checks, and Describe a check opens the composer', async () => {
    api.getSurveyConfig.mockResolvedValue({
      ...config('Household 2026'),
      config_data: {
        ...config('Household 2026').config_data,
        kobo_tool: { survey: [{ type: 'integer', name: 'age', label: 'Age' }], choices: [] },
      },
    });
    const view = await renderPage();
    fireEvent.click(view.getByRole('button', { name: 'Quality checks' }));
    expect(await view.findByLabelText('Interview too short')).toBeTruthy();
    expect(view.getByRole('button', { name: 'Turn on 1 check' })).toBeTruthy();

    fireEvent.click(view.getByRole('button', { name: 'Describe a check' }));
    expect(await view.findByRole('textbox', { name: 'Describe the check' })).toBeTruthy();
  });
});

describe("SurveySettingsPage don't-know text answers", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getSurveyConfig.mockResolvedValue(config('Household 2026'));
  });
  afterEach(cleanup);

  it('adds a typed answer once and saves it with the survey', async () => {
    api.updateSurvey.mockImplementation(
      async (_id, update) => ({ ...config('Household 2026'), config_data: update.config_data }) as SurveyConfig
    );
    const view = await renderPage();
    const input = view.getByLabelText("Add a don't-know text answer");

    fireEvent.change(input, { target: { value: ' ne sait pas ' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.change(input, { target: { value: 'Ne sait pas' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(view.getAllByRole('button', { name: /^Remove ne sait pas$/i })).toHaveLength(1);

    fireEvent.click(view.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(api.updateSurvey).toHaveBeenCalled());
    expect(api.updateSurvey.mock.calls[0][1].config_data?.special_values).toMatchObject({
      dk_text_values: ['ne sait pas'],
    });
    await waitFor(() => expect(view.queryByRole('button', { name: 'Save changes' })).toBeNull());
  });
});
