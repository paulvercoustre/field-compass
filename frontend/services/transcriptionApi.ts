/**
 * Audio transcription (ElevenLabs Scribe): a survey's settings, starting work,
 * and a submission's transcripts and recordings.
 * See docs/specs/audio-transcription.md, part A.
 */

import { API_BASE_URL, apiFetch, authHeaders, request } from './apiBase';
import { RunSummary } from './activityApi';

export interface TranscriptionLanguage {
  /** ISO 639-3, as Scribe names it. */
  code: string;
  name: string;
}

export interface FormLanguage {
  /** As written in the form, e.g. "Français (fr)". */
  label: string;
  /** The Scribe language it matches, or null when Scribe does not list it. */
  code: string | null;
  name: string | null;
}

export interface KoboPause {
  reason: 'permission' | 'unsupported' | string;
  message: string;
  at: string;
}

export interface TranscriptionEstimate {
  mode: 'missing' | 'all';
  recordings: number;
  known_minutes: number | null;
  remaining_minutes: number;
}

export interface TranscriptSegment {
  speaker: string | null;
  start: number | null;
  end: number | null;
  text: string;
}

export type KoboStatus = 'not_sent' | 'pending' | 'sent' | 'failed' | 'unsupported' | 'edited_in_kobo';

export interface Transcript {
  /** "kobo": the transcript Kobo shows, typed or made there (or ours, corrected there). */
  source: 'elevenlabs' | 'kobo';
  status: 'pending' | 'running' | 'success' | 'failed' | 'skipped' | 'not_run_allowance' | 'cancelled';
  skip_reason: 'missing_file' | 'too_long' | 'no_speech' | null;
  text: string | null;
  segments: TranscriptSegment[] | null;
  language_code: string | null;
  language_name: string | null;
  language_probability: number | null;
  audio_seconds: number | null;
  last_error: string | null;
  finished_at: string | null;
  kobo_status: KoboStatus;
  kobo_last_error: string | null;
  kobo_sent_at: string | null;
}

/**
 * One version of an answer's transcript or translation: every text it has
 * had, made here, saved in Kobo, or removed (no text). See
 * docs/specs/version-history.md.
 */
export interface TextVersion {
  version_id: number;
  /** Null: removed. */
  text: string | null;
  /** "field_compass": made here by AI; "kobo": typed, corrected or made in Kobo. */
  origin: 'field_compass' | 'kobo';
  model: string | null;
  /** When imported from Kobo: manual_transcription, automatic_google_translation… */
  kobo_action: string | null;
  language: string | null;
  made_at: string | null;
  /** Who started the work, when made here. */
  user_name: string | null;
  /** Translations: made from another text than the current transcript (null: unknown). */
  of_earlier_text?: boolean | null;
}

export interface AudioAnswer {
  question_path: string;
  label: string;
  filename: string | null;
  has_recording: boolean;
  transcribed: boolean;
  /** Every text its transcript has had, newest first. */
  versions?: TextVersion[];
  transcript: Transcript | null;
}

export interface SubmissionTranscripts {
  enabled: boolean;
  send_to_kobo: boolean;
  expected_language: string | null;
  answers: AudioAnswer[];
}

export const estimateTranscription = (surveyId: string, mode: 'missing' | 'all') =>
  request<TranscriptionEstimate>(`/api/surveys/${surveyId}/transcripts/estimate?mode=${mode}`);

/** Transcribe recordings already pulled, now; returns the run to follow. */
export const transcribeNow = (surveyId: string, mode: 'missing' | 'all') =>
  request<RunSummary>(`/api/surveys/${surveyId}/transcripts/run?mode=${mode}`, { method: 'POST' });

export const sendTranscriptsToKobo = (surveyId: string) =>
  request<RunSummary>(`/api/surveys/${surveyId}/transcripts/send-to-kobo`, { method: 'POST' });

export const getSubmissionTranscripts = (koboId: number, surveyId: string) =>
  request<SubmissionTranscripts>(
    `/api/submissions/${koboId}/transcripts?${new URLSearchParams({ survey_id: surveyId })}`
  );

/**
 * A recording, fetched with the user's session (an <audio> element cannot
 * send the auth header itself). Returns an object URL to revoke when done.
 */
export const loadRecording = async (koboId: number, surveyId: string, questionPath: string): Promise<string> => {
  const params = new URLSearchParams({ survey_id: surveyId, question: questionPath });
  const response = await apiFetch(`${API_BASE_URL}/api/submissions/${koboId}/audio?${params}`, {
    headers: authHeaders(),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Could not load the recording.');
  }
  return URL.createObjectURL(await response.blob());
};
