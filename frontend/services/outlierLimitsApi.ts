import type { QualityChecksForm } from '../utils/qualityCheckSettings';
import { request } from './apiBase';

/** A question's answers as bars (backend/services/answer_chart.py). Places are shares of the width, 0 to 1. */
export interface AnswerChart {
  bars: { from: number; to: number; count: number; flagged: number }[];
  /** Where the limits are; null for none, or one too far from the answers to draw. */
  lower: number | null;
  upper: number | null;
  ticks: { at: number; value: number }[];
  /** Answers too far from the rest to draw. */
  below: { count: number; furthest: number } | null;
  above: { count: number; furthest: number } | null;
}

/** What the outlier check does on one question (backend/services/outlier_limits.py). */
export interface QuestionLimits {
  name: string;
  /** Null: nothing is flagged on that side. */
  lower: number | null;
  upper: number | null;
  /** 0 is never flagged, even under the lower limit. */
  zero_allowed: boolean;
  /** How many submissions have an answer outside the limits. */
  flagged: number;
  /** From fewer than 100 answers: the limits can still move a lot. */
  early: boolean;
  /** Why there are no limits, when there are none. */
  no_limits: 'few_answers' | 'same_answers' | null;
  /** The answers on a plain and on a log scale; null when there are none. */
  chart: AnswerChart | null;
  log_chart: AnswerChart | null;
  /** The limits are drawn on a log scale. */
  log_scale: boolean;
}

export type OutlierSettings = Pick<
  QualityChecksForm,
  'outlier_variables' | 'outlier_method' | 'outlier_threshold' | 'outlier_log_transform_variables'
>;

export interface OutlierLimits {
  questions: QuestionLimits[];
  /** How many submissions were counted, and how many have an outlier on any question. */
  submissions: number;
  submissions_flagged: number;
  /** Only the newest 20,000 submissions, or what 8 seconds allowed, were counted. */
  truncated: boolean;
}

/** Each question's limits under these settings, saved or not. Saves nothing. */
export const getOutlierLimits = (surveyId: string, settings: OutlierSettings) =>
  request<OutlierLimits>(`/api/surveys/${surveyId}/outlier-limits`, {
    method: 'POST',
    body: JSON.stringify(settings),
  });
