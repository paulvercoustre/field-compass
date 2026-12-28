import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import FormPage from './FormPage';

const navigate = vi.fn();
let mockSelectedSurvey = {
  survey_id: 's-1',
  survey_name: 'Household Survey',
  permission: 'owner',
};

vi.mock('../contexts/SurveyContext', () => ({
  useSurvey: () => ({
    selectedSurvey: mockSelectedSurvey,
    surveys: [mockSelectedSurvey],
  }),
}));

vi.mock('../contexts/NavigationContext', () => ({
  useNavigation: () => ({ navigate }),
}));

vi.mock('../components/linter/FormLintPanel', () => ({
  default: ({ autoRunKey }: { autoRunKey?: number }) => <div>Form check, run {autoRunKey}</div>,
}));

const getSurveyConfig = vi.fn();
const updateSurvey = vi.fn();
const fetchFormChanges = vi.fn();
const syncFormAndHistory = vi.fn();
const acknowledgeFormChanges = vi.fn();

vi.mock('../services/progressApi', () => ({
  getSurveyConfig: (...args: unknown[]) => getSurveyConfig(...args),
  updateSurvey: (...args: unknown[]) => updateSurvey(...args),
}));

vi.mock('../services/formChangesApi', () => ({
  fetchFormChanges: (...args: unknown[]) => fetchFormChanges(...args),
  syncFormAndHistory: (...args: unknown[]) => syncFormAndHistory(...args),
  acknowledgeFormChanges: (...args: unknown[]) => acknowledgeFormChanges(...args),
}));

describe('FormPage', () => {
  afterEach(cleanup);

  beforeEach(() => {
    vi.clearAllMocks();
    mockSelectedSurvey = {
      survey_id: 's-1',
      survey_name: 'Household Survey',
      permission: 'owner',
    };
    getSurveyConfig.mockResolvedValue({
      survey_id: 's-1',
      survey_name: 'Household Survey',
      kobo_asset_id: 'a123',
      config_data: {
        kobo_tool: {
          survey: [
            {
              name: 'income',
              type: 'integer',
              'label::English (en)': 'Monthly income',
              group_path: 'economics',
              'group_label::English (en)': 'Household economics',
              required: 'yes',
              constraint: '. >= 0',
            },
            {
              name: 'water',
              type: 'select_one',
              list_name: 'water_sources',
              'label::English (en)': 'Primary water source',
              group_path: 'economics',
              'group_label::English (en)': 'Household economics',
            },
          ],
          choices: [
            { list_name: 'water_sources', name: 'piped', 'label::English (en)': 'Piped water' },
            { list_name: 'water_sources', name: 'well', 'label::English (en)': 'Protected well' },
          ],
          has_audit: true,
        },
      },
    });
  });

  it('opens on the Questions tab and lets users browse and search the questionnaire', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: 'v2abcdef99',
      unacknowledged_count: 1,
      unacknowledged_mid_collection: 1,
      changes: [],
    });

    const view = render(<FormPage />);
    await waitFor(() => expect(view.getByText('Monthly income')).toBeTruthy());
    expect(view.getByText('Household economics')).toBeTruthy();
    expect(view.getByText('Primary water source')).toBeTruthy();
    expect(view.getByText('Piped water')).toBeTruthy();
    expect(view.getByText('. >= 0')).toBeTruthy();

    fireEvent.change(view.getByRole('searchbox', { name: 'Find a question or choice' }), {
      target: { value: 'Protected well' },
    });
    expect(view.queryByText('Monthly income')).toBeNull();
    expect(view.getByText('Primary water source')).toBeTruthy();
  });

  it('shows detected mid-collection form changes and affected checks on the Changes tab', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: 'v2abcdef99',
      unacknowledged_count: 1,
      unacknowledged_mid_collection: 1,
      changes: [
        {
          change_id: 1,
          detected_at: '2026-12-17T09:00:00Z',
          source: 'kobo_history',
          kobo_version_id: 'v2abcdef99',
          previous_version_id: 'v100000011',
          submissions_before: 142,
          submissions_on_version: 58,
          mid_collection: true,
          summary: {
            questions_added: 1,
            questions_removed: 1,
            questions_modified: 1,
            choices_changed: 0,
            audit_changed: false,
            affected_checks: 1,
          },
          changes: [
            {
              kind: 'question_removed',
              severity: 'breaking',
              name: 'water',
              label: 'Main water source',
              field: null,
              before: 'select_one',
              after: null,
            },
            {
              kind: 'question_modified',
              severity: 'warning',
              name: 'income',
              label: 'Monthly income',
              field: 'relevant',
              before: "${consent} = 'yes'",
              after: "${consent} = 'yes' and ${adult} = '1'",
            },
          ],
          affected_checks: [
            {
              kind: 'custom_check',
              name: 'Water source check',
              variable: 'water',
              reason: 'Question was removed from the form',
            },
          ],
          acknowledged_at: null,
        },
      ],
    });

    const view = render(<FormPage requestedTab={{ tab: 'changes', at: 1 }} />);
    await waitFor(() => expect(view.getByText(/Mid-collection · after 142 submissions/)).toBeTruthy());
    expect(view.getByText(/Kobo deployment history/)).toBeTruthy();
    expect(view.getByText(/58 collected on this version/)).toBeTruthy();
    expect(view.getByText(/1 removed · 1 added · 1 edited/)).toBeTruthy();
    expect(view.getByText('Active Field Compass checks affected by this change')).toBeTruthy();
    expect(view.getByText('Water source check')).toBeTruthy();
    expect(view.getByText('Skip logic')).toBeTruthy();

    fireEvent.click(view.getByRole('button', { name: 'Open Quality checks' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'settings', tab: 'quality' });

    fireEvent.click(view.getByRole('button', { name: 'Form check' }));
    expect(view.getByText('Form check, run 0')).toBeTruthy();
  });

  it('offers Sync version history from Kobo when no form changes exist yet', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: null,
      unacknowledged_count: 0,
      unacknowledged_mid_collection: 0,
      changes: [],
    });
    syncFormAndHistory.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: 'v2abcdef99',
      unacknowledged_count: 1,
      unacknowledged_mid_collection: 1,
      changes: [],
      form_updated: false,
      synced_count: 2,
    });

    const view = render(<FormPage requestedTab={{ tab: 'changes', at: 1 }} />);
    await waitFor(() => expect(view.getByText('No form changes recorded yet')).toBeTruthy());
    fireEvent.click(view.getByRole('button', { name: 'Sync version history from Kobo' }));
    await waitFor(() => expect(syncFormAndHistory).toHaveBeenCalledWith('s-1'));
    await waitFor(() => expect(view.getByText(/Synced 2 form changes from Kobo/)).toBeTruthy());
  });

  it('checks a form just refreshed from Kobo without being asked', async () => {
    const changes = {
      survey_id: 's-1',
      current_version_id: 'v1111111',
      unacknowledged_count: 0,
      unacknowledged_mid_collection: 0,
      changes: [],
    };
    fetchFormChanges.mockResolvedValue(changes);
    syncFormAndHistory.mockResolvedValue({ ...changes, form_updated: true, synced_count: 0 });

    const view = render(<FormPage requestedTab={{ tab: 'check', at: 1 }} />);
    // Opened, not refreshed: the panel waits for its button (a run of 0 is none).
    await waitFor(() => expect(view.getByText('Form check, run 0')).toBeTruthy());

    fireEvent.click(view.getByRole('button', { name: 'Refresh form' }));

    await waitFor(() => expect(view.getByText('Form check, run 1')).toBeTruthy());
    expect(view.getByText('Form refreshed from Kobo.')).toBeTruthy();
  });

  it('hides stale survey config and refresh button while switching to another survey', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: 'v1111111',
      unacknowledged_count: 0,
      unacknowledged_mid_collection: 0,
      changes: [],
    });

    const view = render(<FormPage />);
    await waitFor(() => expect(view.getByRole('button', { name: 'Refresh form' })).toBeTruthy());

    let resolveSecondConfig!: (val: unknown) => void;
    getSurveyConfig.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSecondConfig = resolve;
        })
    );
    fetchFormChanges.mockResolvedValueOnce({
      survey_id: 's-2',
      current_version_id: 'v2222222',
      unacknowledged_count: 0,
      unacknowledged_mid_collection: 0,
      changes: [],
    });

    mockSelectedSurvey = {
      survey_id: 's-2',
      survey_name: 'Second Survey',
      permission: 'owner',
    };
    view.rerender(<FormPage />);

    // While s-2's config is still loading, s-1's Refresh form button must not be offered.
    expect(view.queryByRole('button', { name: 'Refresh form' })).toBeNull();

    resolveSecondConfig({
      survey_id: 's-2',
      survey_name: 'Second Survey',
      kobo_asset_id: 'a999',
      config_data: {
        kobo_tool: {
          survey: [
            { name: 'q1', type: 'text', 'label::English (en)': 'Q1' },
            { name: 'q2', type: 'text', 'label::English (en)': 'Q2' },
          ],
          choices: [],
          has_audit: false,
        },
      },
    });

    await waitFor(() => expect(view.getByText(/2 variables · Kobo version v2222222/)).toBeTruthy());
    expect(view.getByRole('button', { name: 'Refresh form' })).toBeTruthy();
  });
});
