import { request } from './apiBase';
import type { SurveyConfig } from './progressApi';

/** A check a survey has off, with settings read from its data (backend/services/suggested_checks.py). */
export interface SuggestedCheck {
  key: string;
  title: string;
  /** One plain line of why. */
  why: string;
  /** The setting, said plainly: "Under 15 minutes". */
  setting: string;
  /** What it writes in the survey's config, by section. */
  settings: {
    quality_checks?: Partial<NonNullable<SurveyConfig['config_data']['quality_checks']>>;
    global_parameters?: Partial<NonNullable<SurveyConfig['config_data']['global_parameters']>>;
  };
  /** The form's rules it adopts, by rule name. */
  rules: string[];
  /** How many of the submissions checked it would flag. */
  flagged: number;
  /** Starts ticked: it flags a tenth of them or fewer. */
  ticked: boolean;
}

/** One check a turn-on turned on, and what it flagged then. */
export interface TurnedOnCheck {
  key: string;
  title: string;
  setting: string;
  flagged: number;
}

/** The last time suggested checks were turned on, by someone or by the survey itself. */
export interface TurnedOn {
  at: string;
  automatic: boolean;
  by: string | null;
  /** How many submissions the counts are of. */
  submissions: number;
  checks: TurnedOnCheck[];
}

export interface SuggestedChecksState {
  /** "Skip for now" was chosen. */
  skipped: boolean;
  /** The last turn-on, unless it was undone. */
  turned_on: TurnedOn | null;
}

export interface SuggestedChecks extends SuggestedChecksState {
  /** How many submissions the counts are of. */
  submissions: number;
  /** Not every submission was checked: the newest 20,000, or what 8 seconds allowed. */
  truncated: boolean;
  checks_on: boolean;
  suggestions: SuggestedCheck[];
}

export interface SuggestedChecksChange extends SuggestedChecksState {
  checks_on?: boolean;
  config_data: SurveyConfig['config_data'];
}

const base = (surveyId: string) => `/api/surveys/${surveyId}/suggested-checks`;

/** With `count: false`, only the settings: quick, without checking the submissions. */
export const getSuggestedChecks = (surveyId: string, { count = true }: { count?: boolean } = {}) =>
  request<SuggestedChecks>(count ? base(surveyId) : `${base(surveyId)}?count=false`);

export const applySuggestedChecks = (surveyId: string, keys: string[]) =>
  request<SuggestedChecksChange>(`${base(surveyId)}/apply`, { method: 'POST', body: JSON.stringify({ keys }) });

export const undoSuggestedChecks = (surveyId: string) =>
  request<SuggestedChecksChange>(`${base(surveyId)}/undo`, { method: 'POST' });

export const skipSuggestedChecks = (surveyId: string) =>
  request<SuggestedChecksChange>(`${base(surveyId)}/skip`, { method: 'POST' });

/** What the survey's config keeps about suggested checks, as the screens read it. */
export const suggestedChecksState = (configData: SurveyConfig['config_data'] | undefined): SuggestedChecksState => {
  const state = configData?.suggested_checks;
  const turnedOn = state?.turned_on && !state.undone_at ? state.turned_on : null;
  return { skipped: Boolean(state?.skipped_at), turned_on: turnedOn ?? null };
};
