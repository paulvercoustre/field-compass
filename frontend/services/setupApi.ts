import { request } from './apiBase';

/** How far a survey is through its first run (GET /api/surveys/{id}/setup). */
export interface SurveySetup {
  kobo_connected: boolean;
  has_submissions: boolean;
  checks_on: boolean;
  decided: boolean;
}

export const getSurveySetup = (surveyId: string) => request<SurveySetup>(`/api/surveys/${surveyId}/setup`);
