import { request } from './apiBase';

export type FormChangeSeverity = 'breaking' | 'warning' | 'info';

export type FormChangeKind =
  | 'question_added'
  | 'question_removed'
  | 'question_modified'
  | 'choice_added'
  | 'choice_removed'
  | 'choice_modified'
  | 'audit_changed';

export interface FormChangeItem {
  kind: FormChangeKind;
  severity: FormChangeSeverity;
  name: string;
  label: string;
  list_name?: string | null;
  field?: string | null;
  before?: string | null;
  after?: string | null;
}

export interface AffectedCheckItem {
  kind: 'custom_check' | 'outlier_variable' | 'core_identifier' | 'open_answer';
  name: string;
  variable: string;
  reason: string;
}

export interface FormChangeSummary {
  questions_added: number;
  questions_removed: number;
  questions_modified: number;
  choices_changed: number;
  audit_changed: boolean;
  affected_checks: number;
}

export interface FormChangeEntry {
  change_id: number;
  detected_at: string;
  source: 'pull' | 'manual_refresh' | 'kobo_history' | string;
  kobo_version_id: string | null;
  previous_version_id: string | null;
  submissions_before: number;
  submissions_on_version?: number | null;
  mid_collection: boolean;
  summary: FormChangeSummary;
  changes: FormChangeItem[];
  affected_checks: AffectedCheckItem[];
  acknowledged_at: string | null;
}

export interface FormChangesResponse {
  survey_id: string;
  current_version_id: string | null;
  total_submissions?: number;
  submission_counts_by_version?: Record<string, number>;
  unacknowledged_count: number;
  unacknowledged_mid_collection: number;
  changes: FormChangeEntry[];
}

export interface FormChangesSyncResponse extends FormChangesResponse {
  form_updated: boolean;
  synced_count: number;
}

export async function fetchFormChanges(surveyId: string): Promise<FormChangesResponse> {
  return request<FormChangesResponse>(`/api/surveys/${encodeURIComponent(surveyId)}/form-changes`);
}

export async function syncFormAndHistory(surveyId: string): Promise<FormChangesSyncResponse> {
  return request<FormChangesSyncResponse>(`/api/surveys/${encodeURIComponent(surveyId)}/form-changes/sync`, {
    method: 'POST',
  });
}

export async function acknowledgeFormChanges(surveyId: string): Promise<{ acknowledged: number }> {
  return request<{ acknowledged: number }>(`/api/surveys/${encodeURIComponent(surveyId)}/form-changes/acknowledge`, {
    method: 'POST',
  });
}
