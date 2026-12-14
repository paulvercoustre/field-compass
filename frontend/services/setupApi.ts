import { request } from './apiBase';
import { TurnedOn } from './suggestedChecksApi';

/** How far a survey is through its first run (GET /api/surveys/{id}/setup). */
export interface SurveySetup {
  kobo_connected: boolean;
  has_submissions: boolean;
  checks_on: boolean;
  decided: boolean;
  /** The checks the survey turned on by itself; null for viewers, or when it hasn't. */
  automatic_checks?: TurnedOn | null;
}

export const getSurveySetup = (surveyId: string) => request<SurveySetup>(`/api/surveys/${surveyId}/setup`);
