import { fireEvent, render, waitFor } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import FormPage from './FormPage';

const navigate = vi.fn();

vi.mock('../contexts/SurveyContext', () => ({
  useSurvey: () => ({
    selectedSurvey: {
      survey_id: 's-1',
      survey_name: 'Household Survey',
      permission: 'owner',
    },
  }),
}));

vi.mock('../contexts/NavigationContext', () => ({
  useNavigation: () => ({ navigate }),
}));

vi.mock('../components/linter/FormLintPanel', () => ({
  default: () => <div>Mock FormLintPanel</div>,
}));

const getSurveyConfig = vi.fn();
const fetchFormChanges = vi.fn();
const acknowledgeFormChanges = vi.fn();

vi.mock('../services/progressApi', () => ({
  getSurveyConfig: (...args: unknown[]) => getSurveyConfig(...args),
  updateSurvey: vi.fn(),
}));

vi.mock('../services/formChangesApi', () => ({
  fetchFormChanges: (...args: unknown[]) => fetchFormChanges(...args),
  acknowledgeFormChanges: (...args: unknown[]) => acknowledgeFormChanges(...args),
}));

vi.mock('../services/api', () => ({
  getKoboProjectForm: vi.fn(),
}));

describe('FormPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getSurveyConfig.mockResolvedValue({
      survey_id: 's-1',
      survey_name: 'Household Survey',
      kobo_asset_id: 'a123',
      config_data: {
        kobo_tool: {
          survey: [{ name: 'income', type: 'integer', 'label::English (en)': 'Monthly income' }],
          choices: [],
          has_audit: true,
        },
      },
    });
  });

  it('shows detected mid-collection form changes and affected checks', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: 'v2abcdef99',
      unacknowledged_count: 1,
      unacknowledged_mid_collection: 1,
      changes: [
        {
          change_id: 1,
          detected_at: '2026-12-17T09:00:00Z',
          source: 'pull',
          kobo_version_id: 'v2abcdef99',
          previous_version_id: 'v100000011',
          submissions_before: 142,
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

    const view = render(<FormPage />);
    await waitFor(() => expect(view.getByText(/Mid-collection · after 142 submissions/)).toBeTruthy());
    expect(view.getByText(/1 removed · 1 added · 1 edited/)).toBeTruthy();
    expect(view.getByText('Active Field Compass checks affected by this change')).toBeTruthy();
    expect(view.getByText('Water source check')).toBeTruthy();
    expect(view.getByText('Skip logic')).toBeTruthy();

    fireEvent.click(view.getByRole('button', { name: 'Open Quality checks' }));
    expect(navigate).toHaveBeenCalledWith({ view: 'settings', tab: 'quality' });

    fireEvent.click(view.getByRole('button', { name: 'Form check' }));
    expect(view.getByText('Mock FormLintPanel')).toBeTruthy();
  });

  it('shows calm empty state when no form changes exist', async () => {
    fetchFormChanges.mockResolvedValue({
      survey_id: 's-1',
      current_version_id: null,
      unacknowledged_count: 0,
      unacknowledged_mid_collection: 0,
      changes: [],
    });

    const view = render(<FormPage />);
    await waitFor(() => expect(view.getByText('No form changes detected yet')).toBeTruthy());
  });
});
