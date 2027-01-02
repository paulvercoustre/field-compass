import { ProgressData, PerformanceData, SamplingMode } from '../types';

import { request } from './apiBase';
import { RunSummary } from './activityApi';
import { rememberCheckNames } from '../utils/issueNames';
import type { TurnedOn } from './suggestedChecksApi';

export interface Survey {
  survey_id: string;
  survey_name: string;
  kobo_asset_id: string | null;
  permission?: 'owner' | 'editor' | 'viewer' | 'admin';
  owner_id?: string | null;
  is_owner?: boolean;
  /** A sample survey: made-up submissions, to try the app (backend/services/sample_survey.py). */
  is_sample?: boolean;
  /** A test copy of a survey, which is a sample survey too: the survey it copies, and which copy it is. */
  test_copy?: { of: string | null; number: number } | null;
}

export interface SurveyAccessEntry {
  user_id: string;
  email: string;
  username: string;
  full_name: string | null;
  permission_level: 'owner' | 'editor' | 'viewer';
  granted_at: string;
  granted_by?: string | null;
}

export interface SurveyConfig {
  survey_id: string;
  survey_name: string;
  kobo_asset_id: string | null;
  config_data: {
    core_identifiers?: {
      uuid?: string;
      enumerator?: string;
      date_interview?: string;
      start_time?: string;
      end_time?: string;
      consent?: string;
      audit?: string;
    };
    sampling_frame?: {
      // How this survey expresses targets. Absent on configs stored before the
      // field existed, which are inferred rather than defaulted -- see
      // get_sampling_mode() in backend/services/survey_config.py.
      mode?: SamplingMode | null;
      sampling_cols?: string[];
      admin_level_for_label?: string;
      admin_level_choice_name?: string;
      frame_data?: Record<string, any>[] | null;
      // `total` mode: one number for the whole survey.
      total_target?: number | null;
      // `by_variable` mode: the question whose choice list defines the strata,
      // and a target per choice value. `sampling_cols` mirrors `variable`, so
      // everything that disaggregates keeps reading one field.
      variable?: string | null;
      targets_by_value?: Record<string, number> | null;
    };
    special_values?: {
      // One number in configs written before multiple codes; a list (possibly
      // empty, for none) since. Read with `readDkCodes`.
      dk_value?: number | number[] | null;
      // A list since #59. Configs written before that hold a single string and
      // are not rewritten, so both shapes are read.
      dk_string_value?: string | string[];
      // Whole answers that mean don't know in text questions; none if never set.
      dk_text_values?: string[];
    };
    pii_cols?: string[] | null;
    roster_processing?: {
      roster_uuid?: string;
      roster_configs?: Record<string, any>;
    };
    global_parameters?: {
      data_collection_start_date?: string;
      data_collection_end_date?: string;
      min_survey_duration_minutes?: number | null;
      max_survey_duration_minutes?: number | null;
    };
    quality_checks?: {
      flag_out_of_period?: boolean;
      flag_weekend?: boolean;
      weekend_days?: number[];
      flag_office_hours?: boolean;
      office_hours_start?: string;
      office_hours_end?: string;
      flag_sampling_frame?: boolean;
      flag_outliers?: boolean;
      outlier_variables?: string[];
      outlier_log_transform_variables?: string[];
      outlier_method?: 'auto' | 'iqr' | 'mad' | 'zscore';
      outlier_threshold?: number;
      flag_dk_percentage?: boolean;
      dk_percentage_threshold?: number;
      flag_empty_percentage?: boolean;
      empty_percentage_threshold?: number;
      flag_llm_qualitative?: boolean;
      llm_qualitative_fields?: string[];
      llm_check_types?: ('content_quality' | 'relevance' | 'completeness')[];
    };
    /** Saved through its own endpoint; see services/transcriptionApi.ts. */
    audio_transcription?: {
      enabled?: boolean;
      questions?: string[];
      language?: string | null;
      multiple_speakers?: boolean;
      send_to_kobo?: boolean;
    };
    /** Saved through its own endpoint; see setSurveyMcpAccess. */
    mcp_access_enabled?: boolean;
    /** Written by the server only (services/suggested_checks.py): a save keeps it. */
    suggested_checks?: {
      /** Made since suggested checks: it turns them on by itself once, and starts from new defaults. */
      auto?: boolean;
      skipped_at?: string;
      undone_at?: string;
      turned_on?: TurnedOn;
    };
    kobo_tool?: {
      survey: any[];
      choices: any[];
      label_column_survey?: string; // Column name for survey labels (e.g., 'label::English (en)')
      label_column_choices?: string; // Column name for choice labels (e.g., 'label::English (en)')
      has_audit?: boolean | null; // Whether the form has an `audit` row; null when unknown
    };
  };
  created_at?: string;
  updated_at?: string;
  /** Custom checks' names by check id, so a flag can be named on any page. */
  check_names?: Record<string, string>;
}

export interface SurveyCreate {
  survey_name: string;
  kobo_asset_id?: string | null;
  config_data: SurveyConfig['config_data'];
}

/** Surveys the user can open. */
export const getSurveys = () => request<Survey[]>('/api/surveys');

/** How many submissions need review in each survey, by survey id. */
export const getSurveysToReview = () => request<Record<string, number>>('/api/surveys/to-review');

export const progressApi = {
  /** Every submission but Not approved, against the targets, with the Approved part. */
  getProgressData: (surveyId: string) =>
    request<ProgressData>(`/api/progress?${new URLSearchParams({ survey_id: surveyId })}`),

  /** Field team's figures; a period narrows them to submissions sent within it (YYYY-MM-DD). */
  getPerformanceData: (surveyId: string, period: { startDate?: string; endDate?: string } = {}) => {
    const params = new URLSearchParams({ survey_id: surveyId });
    if (period.startDate) params.append('start_date', period.startDate);
    if (period.endDate) params.append('end_date', period.endDate);
    return request<PerformanceData>(`/api/performance?${params}`);
  },
};

/** A survey's full configuration, with the caller's permission on it. */
export const getSurveyConfig = async (surveyId: string) => {
  const config = await request<SurveyConfig & { permission?: string; is_owner?: boolean }>(`/api/surveys/${surveyId}`);
  rememberCheckNames(config.check_names, surveyId);
  return config;
};

/** A new survey, with the pull that brings its submissions in, when it could start. */
export type CreatedSurvey = SurveyConfig & { first_pull?: RunSummary | null };

export const createSurvey = (surveyData: SurveyCreate) =>
  request<CreatedSurvey>('/api/surveys', { method: 'POST', body: JSON.stringify(surveyData) });

/** The user's sample survey, made now if they have none: no Kobo project needed. */
export const addSampleSurvey = () =>
  request<{ survey_id: string; survey_name: string; created: boolean }>('/api/surveys/sample', { method: 'POST' });

export const updateSurvey = (surveyId: string, updates: Partial<SurveyCreate>) =>
  request<SurveyConfig>(`/api/surveys/${surveyId}`, { method: 'PUT', body: JSON.stringify(updates) });

/** Deletes the survey and all its data. */
export const deleteSurvey = async (surveyId: string): Promise<void> => {
  await request(`/api/surveys/${surveyId}`, { method: 'DELETE' });
};

/**
 * Run every submission's AI check again, now (owner only): a refresh from
 * Kobo as the caller. `run` is null when it could not start (one is under
 * way): the next refresh runs them.
 */
export const rerunAiChecks = (surveyId: string) =>
  request<{ submissions: number; started: boolean; run: RunSummary | null }>(
    `/api/surveys/${surveyId}/ai-checks/rerun`,
    { method: 'POST' }
  );

/** Allow or block AI assistant (MCP) access on this survey (survey owner only). */
export const setSurveyMcpAccess = async (surveyId: string, enabled: boolean): Promise<boolean> => {
  const data = await request<{ mcp_access_enabled: boolean }>(`/api/surveys/${surveyId}/mcp-access`, {
    method: 'PUT',
    body: JSON.stringify({ enabled }),
  });
  return data.mcp_access_enabled;
};

// ============================================================================
// Survey sharing
// ============================================================================

export const getSurveyAccess = (surveyId: string) => request<SurveyAccessEntry[]>(`/api/surveys/${surveyId}/access`);

/** A survey shared with an address with no confirmed account yet, not yet accepted. */
export interface SurveyInvitation {
  invitation_id: string;
  email: string;
  permission_level: 'editor' | 'viewer';
  invited_by: string | null;
  sent_at: string;
  expires_at: string;
  expired: boolean;
}

/**
 * Shared at once with a confirmed account ("shared"), or an invitation
 * emailed to anyone else ("invited").
 */
export type ShareResult = { status: 'shared' } | ({ status: 'invited' } & SurveyInvitation);

export const shareSurvey = (surveyId: string, email: string, permissionLevel: 'editor' | 'viewer') =>
  request<ShareResult>(`/api/surveys/${surveyId}/access`, {
    method: 'POST',
    body: JSON.stringify({ email, permission_level: permissionLevel }),
  });

export const getSurveyInvitations = (surveyId: string) =>
  request<SurveyInvitation[]>(`/api/surveys/${surveyId}/invitations`);

export const resendInvitation = (surveyId: string, invitationId: string) =>
  request<SurveyInvitation>(`/api/surveys/${surveyId}/invitations/${invitationId}/resend`, { method: 'POST' });

export const withdrawInvitation = async (surveyId: string, invitationId: string): Promise<void> => {
  await request(`/api/surveys/${surveyId}/invitations/${invitationId}`, { method: 'DELETE' });
};

export const updateSurveyAccess = async (
  surveyId: string,
  userId: string,
  permissionLevel: 'editor' | 'viewer'
): Promise<void> => {
  await request(`/api/surveys/${surveyId}/access/${userId}`, {
    method: 'PUT',
    body: JSON.stringify({ permission_level: permissionLevel }),
  });
};

export const revokeSurveyAccess = async (surveyId: string, userId: string): Promise<void> => {
  await request(`/api/surveys/${surveyId}/access/${userId}`, { method: 'DELETE' });
};

// ============================================================================
// Validation rules
// ============================================================================

export interface ValidationRule {
  rule_id: string;
  survey_id: string;
  rule_name: string;
  /** The name people read: a check adopted from the form has a technical `rule_name`. */
  name?: string;
  rule_data: {
    check_id?: string;
    issue: string;
    check_expression: string;
    variables_involved?: string[];
    roster_name?: string | null;
    /** 'xlsform' for a formula check; absent on older expression rules. */
    syntax?: 'xlsform';
    source?: string;
    created_by?: string;
  };
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
  /** Things worth a second look in a check that was saved anyway. */
  warnings?: { message: string; where: string }[];
}

type RuleData = Partial<ValidationRule['rule_data']>;

interface ValidationRuleCreate {
  rule_name: string;
  rule_data: RuleData;
  is_active?: boolean;
}

interface ValidationRuleUpdate {
  rule_name?: string;
  rule_data?: RuleData;
  is_active?: boolean;
}

export const getValidationRules = (surveyId: string) => request<ValidationRule[]>(`/api/surveys/${surveyId}/rules`);

export const createValidationRule = (surveyId: string, ruleData: ValidationRuleCreate) =>
  request<ValidationRule>(`/api/surveys/${surveyId}/rules`, {
    method: 'POST',
    body: JSON.stringify(ruleData),
  });

export const updateValidationRule = (surveyId: string, ruleId: string, updates: ValidationRuleUpdate) =>
  request<ValidationRule>(`/api/surveys/${surveyId}/rules/${ruleId}`, {
    method: 'PUT',
    body: JSON.stringify(updates),
  });

export const deleteValidationRule = async (surveyId: string, ruleId: string): Promise<void> => {
  await request(`/api/surveys/${surveyId}/rules/${ruleId}`, { method: 'DELETE' });
};
