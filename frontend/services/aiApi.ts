/**
 * AI check writing: from a description, or suggested from the survey's form.
 * The server checks what the AI wrote against the form before it comes back.
 */

import { request } from './apiBase';

export interface GeneratedCheck {
  name: string;
  message: string;
  formula: string;
  roster_name: string | null;
  warnings: string[];
}

/** A check written from a plain-language description. Not saved. */
export const generateRuleFromNaturalLanguage = (surveyId: string, prompt: string) =>
  request<GeneratedCheck>('/api/ai/generate-rule', {
    method: 'POST',
    body: JSON.stringify({ survey_id: surveyId, prompt }),
  });

/** Checks the AI suggests from the survey's form. Not saved. */
export const getSuggestedRules = (surveyId: string) =>
  request<GeneratedCheck[]>('/api/ai/suggest-rules', {
    method: 'POST',
    body: JSON.stringify({ survey_id: surveyId }),
  });
