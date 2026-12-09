/**
 * Custom checks written as formulas: what is wrong with one, and what it
 * would flag among the survey's submissions, before it is saved
 * (backend/routers/validation_rules.py).
 */

import { request } from './apiBase';

export interface CheckProblem {
  message: string;
  where: 'formula' | 'message' | 'roster_name' | string;
}

export interface CheckReport {
  ok: boolean;
  errors: CheckProblem[];
  warnings: CheckProblem[];
  references: string[];
}

export interface CheckExample {
  submission_id: number;
  submitted_at: string | null;
  message: string;
  values: Record<string, unknown>;
  flags_in_submission: number;
}

export interface CheckPreview {
  report: CheckReport;
  submissions: number;
  truncated: boolean;
  flagged: number;
  flags: number;
  could_not_tell: number;
  errors: number;
  error: string | null;
  examples: CheckExample[];
}

export interface FormulaInput {
  formula: string;
  message?: string;
  roster_name?: string | null;
}

export const validateCheck = (surveyId: string, input: FormulaInput) =>
  request<CheckReport>(`/api/surveys/${surveyId}/rules/validate`, { method: 'POST', body: JSON.stringify(input) });

export const previewCheck = (surveyId: string, input: FormulaInput) =>
  request<CheckPreview>(`/api/surveys/${surveyId}/rules/preview`, { method: 'POST', body: JSON.stringify(input) });

/** The report a refused save carries (422), if the error is one. */
export const refusalReport = (error: unknown): CheckReport | null => {
  const detail = (error as { body?: { detail?: unknown } } | null)?.body?.detail as Partial<CheckReport> | undefined;
  return detail && Array.isArray(detail.errors) ? (detail as CheckReport) : null;
};
