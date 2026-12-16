/**
 * Open answers: a survey's typed and recorded answers transcribed, translated
 * and reviewed by AI, set up in one place (backend/services/open_answers.py).
 */

import { request } from './apiBase';
import { RunSummary } from './activityApi';
import { FormLanguage, KoboPause, TranscriptionLanguage } from './transcriptionApi';

export type OpenAnswerStep = 'transcribe' | 'translate' | 'review';
export const STEPS: OpenAnswerStep[] = ['transcribe', 'translate', 'review'];

export interface OpenQuestion {
  path: string;
  name: string;
  label: string;
  kind: 'text' | 'audio';
  in_repeat: boolean;
  /** It asks for personal information (PII): left out unless the owner adds it. */
  personal: boolean;
  transcribe: boolean;
  translate: boolean;
  review: boolean;
}

interface FeatureKey {
  /** "own": the owner's own key; "operator": Field Compass's, within the included usage. */
  source: 'own' | 'operator' | null;
  label: string | null;
  paused: string | null;
  viewer_is_owner: boolean;
}

export interface OpenAnswers {
  enabled: boolean;
  /** Ever saved: false shows the suggestion to turn it on. */
  set_up: boolean;
  acknowledged: boolean;
  /** ISO 639-3: what the team reads; answers are translated into it. */
  language: string;
  /** The recordings' language when the owner chose one; null: detected. */
  recording_language: string | null;
  multiple_speakers: boolean;
  send_to_kobo: boolean;
  questions: OpenQuestion[];
  /** Steps for which only answers stored after this time get the work. */
  new_only_since: Partial<Record<OpenAnswerStep, string>>;
  can_edit: boolean;
  viewer_is_owner: boolean;
  has_audio: boolean;
  languages: TranscriptionLanguage[];
  form_languages: FormLanguage[];
  kobo_pause: KoboPause | null;
  transcription: {
    available: boolean;
    key: FeatureKey;
    allowance: { limit_minutes: number; used_minutes: number; remaining_minutes: number } | null;
    counts: {
      success: number;
      in_progress: number;
      failed: number;
      from_kobo: number;
      kobo: { unsent: number; unsupported: number };
    };
  };
  translation: {
    available: boolean;
    key: FeatureKey;
    allowance: { limit: number; used: number; remaining: number } | null;
    counts: {
      success: number;
      in_progress: number;
      failed: number;
      from_kobo: number;
      kobo: { unsent: number };
    };
  };
  review: {
    available: boolean;
    key: FeatureKey;
    allowance: { limit: number; used: number; remaining: number } | null;
  };
}

export interface OpenAnswersInput {
  enabled: boolean;
  language: string;
  send_to_kobo: boolean;
  multiple_speakers: boolean;
  recording_language: string | null;
  questions: Array<Pick<OpenQuestion, 'path' | OpenAnswerStep>>;
  acknowledge?: boolean;
  answers_in?: 'all' | 'new_only';
}

interface BacklogPart {
  count: number;
  /** What is left this month on the included usage; null on the owner's own key. */
  left: number | null;
  fits: boolean;
}

/** What the answers already in still need. */
export interface Backlog {
  transcribe: BacklogPart & { minutes: number };
  translate: BacklogPart;
  review: BacklogPart;
  submissions: number;
  any: boolean;
  fits: boolean;
}

export interface SaveResult {
  settings: OpenAnswers;
  backlog: Backlog | null;
  /** The answers already in need more than fits: the owner chooses. */
  asked: boolean;
  /** The answers already in, being done now. */
  run: RunSummary | null;
  /** Saved, but the answers already in can't be done yet, and why. */
  blocked: string | null;
}

const url = (surveyId: string) => `/api/surveys/${surveyId}/open-answers`;

export const getOpenAnswers = (surveyId: string) => request<OpenAnswers>(url(surveyId));

export const saveOpenAnswers = (surveyId: string, input: OpenAnswersInput) =>
  request<SaveResult>(url(surveyId), { method: 'PUT', body: JSON.stringify(input) });

/** What the answers already in need, whatever was chosen for them before. */
export const getAnswersIn = (surveyId: string) => request<Backlog>(`${url(surveyId)}/answers-in`);

/** "all": do the answers already in now; "new_only": leave them. */
export const chooseAnswersIn = (surveyId: string, choice: 'all' | 'new_only') =>
  request<{ settings: OpenAnswers; run: RunSummary | null }>(`${url(surveyId)}/answers-in`, {
    method: 'POST',
    body: JSON.stringify({ choice }),
  });
