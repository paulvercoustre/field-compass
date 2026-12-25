/**
 * Pre-testing a form before the pilot: made-up interviews that show what its
 * skip logic, constraints and checks get wrong. No submission is read. Runs
 * with AI respondents are kept, apart from submissions.
 */

import { orMessage, request } from './apiBase';

export interface PretestFinding {
  kind: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  details: string;
  questions: string[];
}

export type PretestCheckStatus = 'fires' | 'always' | 'prevented' | 'never' | 'broken' | 'not_tested';

export interface PretestCheck {
  name: string;
  built_in: boolean;
  status: PretestCheckStatus;
  details: string;
  /** Answers that make it flag, by question name. */
  example: Record<string, unknown> | null;
}

export interface PretestReport {
  interviews: number;
  questions: number;
  questions_reached: number;
  /** Questions asked in the shortest and the longest interview. */
  shortest: number;
  longest: number;
  findings: PretestFinding[];
  checks: PretestCheck[];
  not_tested: Array<{ question: string; what: string; why: string }>;
  /** False when time ran out before everything was tried. */
  complete: boolean;
  form_logic_missing: boolean;
}

export type PeopleProblemKind =
  | 'answer_refused'
  | 'no_options'
  | 'flagged_by_check'
  | 'never_asked'
  | 'required_not_answered'
  | 'not_an_option'
  | 'no_such_question';

export interface PeopleProblem {
  kind: PeopleProblemKind;
  /** The question's name, or the check's. */
  subject: string;
  label: string | null;
  details: string;
  count: number;
  people: string[];
  examples: string[];
}

export interface PeopleReport {
  people: number;
  problems: PeopleProblem[];
  interviews: Array<{
    who: string;
    questions_asked: number;
    answers: Array<{ question: string; answer: string }>;
  }>;
}

/** A kept run with AI respondents. */
export interface PretestRunSummary {
  run_id: string;
  created_at: string;
  created_by: string | null;
  people: number;
  problems: number;
}

export interface PretestRun extends PretestRunSummary {
  report: PeopleReport;
}

const path = (surveyId: string, what: string, labelColumn?: string | null) =>
  `/api/surveys/${surveyId}/${what}${labelColumn ? `?label_column=${encodeURIComponent(labelColumn)}` : ''}`;

/** Interviews made up by rules: free, and the same every time for the same form. */
export const pretestForm = (surveyId: string, labelColumn?: string | null) =>
  orMessage(
    request<PretestReport>(path(surveyId, 'pretest', labelColumn), { method: 'POST' }),
    'Could not pre-test this form.'
  );

/** Interviews with people the AI writes. Counts as one AI request, and the run is kept. */
export const pretestWithPeople = (surveyId: string, labelColumn?: string | null) =>
  orMessage(
    request<PretestRun>(path(surveyId, 'pretest/people', labelColumn), { method: 'POST' }),
    'Could not interview AI respondents.'
  );

/** The runs kept, newest first. */
export const fetchPretestRuns = (surveyId: string) =>
  orMessage(request<PretestRunSummary[]>(path(surveyId, 'pretest/runs')), 'Could not load the earlier runs.');

export const fetchPretestRun = (surveyId: string, runId: string) =>
  orMessage(request<PretestRun>(path(surveyId, `pretest/runs/${runId}`)), 'Could not open this run.');
