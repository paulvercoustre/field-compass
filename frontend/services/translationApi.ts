/**
 * Translation: a survey's settings, starting work, and a submission's
 * translations. A survey translates the answers to the questions its owner
 * picks -- typed answers, and transcripts of audio questions -- into one
 * language. See docs/specs/translation.md.
 */

import { request } from './apiBase';
import { RunSummary } from './activityApi';
import { KoboStatus, TextVersion } from './transcriptionApi';

export interface Translation {
  source: 'text' | 'transcript';
  /** "kobo": the translation Kobo shows, typed or made there (or ours, corrected there). */
  origin: 'ai' | 'kobo';
  /** "removed": there is none now (removed with its answer or transcript, or in Kobo); only its history is left. */
  status: 'pending' | 'running' | 'success' | 'failed' | 'skipped' | 'not_run_allowance' | 'cancelled' | 'removed';
  skip_reason: 'same_language' | 'no_text' | null;
  language: string;
  language_name: string | null;
  text: string | null;
  last_error: string | null;
  finished_at: string | null;
  kobo_status: KoboStatus;
  kobo_last_error: string | null;
  kobo_sent_at: string | null;
  /** Made from an earlier transcript than the one it is shown with. */
  out_of_date?: boolean;
  /** Every text it has had, newest first. */
  versions?: TextVersion[];
}

export interface SubmissionTranslations {
  enabled: boolean;
  language: string | null;
  language_name: string | null;
  send_to_kobo: boolean;
  /** The question paths the survey translates. */
  questions: string[];
  /** By question path. */
  answers: Record<string, Translation>;
}

/**
 * Translate answers already pulled, now; returns the run to follow.
 * "out_of_date": only translations made from an earlier transcript, Kobo's too.
 * "all" with `includeKobo`: the translations made or corrected in Kobo are
 * redone too (their text stays in each answer's history).
 */
export const translateNow = (
  surveyId: string,
  mode: 'missing' | 'all' | 'out_of_date',
  { includeKobo = false }: { includeKobo?: boolean } = {}
) =>
  request<RunSummary>(
    `/api/surveys/${surveyId}/translations/run?mode=${mode}${includeKobo ? '&include_kobo=true' : ''}`,
    { method: 'POST' }
  );

/**
 * Read every transcript and translation Kobo saved for the survey's audio
 * answers, in the background; returns the run to follow.
 */
export const importKoboHistory = (surveyId: string) =>
  request<RunSummary>(`/api/surveys/${surveyId}/kobo-history/import`, { method: 'POST' });

/** Translated transcripts not yet in Kobo, whose transcript Kobo shows. */
export const sendTranslationsToKobo = (surveyId: string) =>
  request<RunSummary>(`/api/surveys/${surveyId}/translations/send-to-kobo`, { method: 'POST' });

export const getSubmissionTranslations = (koboId: number, surveyId: string) =>
  request<SubmissionTranslations>(
    `/api/submissions/${koboId}/translations?${new URLSearchParams({ survey_id: surveyId })}`
  );
