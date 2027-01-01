/** What to ask Claude, ChatGPT or Gemini once it is connected: to copy, or to open Claude with. */

import { mcpServerUrl } from '../services/assistantTokensApi';
import { Period, PERIODS, periodDates } from './period';

export const suggestChecksPrompt = (surveyName?: string): string =>
  `Look at my survey${surveyName ? ` “${surveyName}”` : ''} in Field Compass and suggest consistency checks. ` +
  'Test them on the data, show me what each one flags, and add only the ones I agree to.';

export const IMPROVE_CHECKS_PROMPT =
  'Which of my Field Compass checks flag the most submissions? Suggest how to make them more accurate.';

/** The pages Claude can be asked about, each with its own question. */
export type ClaudeTopic = 'submissions' | 'quality' | 'team' | 'checks';

interface AskedSurvey {
  survey_id: string;
  survey_name: string;
}

const QUESTIONS: Record<ClaudeTopic, string> = {
  submissions:
    'Go through the submissions that need review. Group them by problem in a short table, and say which to open first ' +
    'and why, with a link to each. Don’t record any decision until I tell you which.',
  quality:
    'Find the main data quality problems: which checks flag the most, and whether a question or a few enumerators ' +
    'explain it. Give me a short table with what to do about each problem while data collection is still under way.',
  team:
    'Compare each enumerator’s results with the whole team’s. Give me a short table of who to call first, what about, ' +
    'and what to ask on the call.',
  checks:
    'Suggest consistency checks. Test them on the data, show me what each one flags, and add only the ones I agree to.',
};

/**
 * A survey's name is typed by people, and here it lands in a message sent in
 * the user's own name: on one line, without the quotes that close it, and short.
 */
const inOneLine = (name: string): string => {
  const line = name.replace(/["“”\s]+/g, ' ').trim();
  return line.length > 100 ? `${line.slice(0, 99)}…` : line;
};

/** The question for a page, about this survey and the period shown on the page. */
export const claudePrompt = (topic: ClaudeTopic, survey: AskedSurvey, period: Period = 'all'): string => {
  const { startDate, endDate } = periodDates(period);
  const label = PERIODS.find((p) => p.value === period)?.label.toLowerCase();
  const dates = startDate && endDate ? ` Only the ${label}: ${startDate} to ${endDate}.` : '';
  return (
    `Use the Field Compass connector to look at my survey “${inOneLine(survey.survey_name)}” ` +
    `(survey ID: ${survey.survey_id}). ${QUESTIONS[topic]}${dates}`
  );
};

/** A new chat in Claude with the message written, for the user to read and send. */
const claudeChatUrl = (prompt: string): string => `https://claude.ai/new?q=${encodeURIComponent(prompt)}`;

export const openTab = (url: string) => window.open(url, '_blank', 'noopener,noreferrer');

export const openInClaude = (prompt: string) => openTab(claudeChatUrl(prompt));

/**
 * Where Field Compass is added to Claude: its page in Claude's directory, or,
 * for a copy hosted elsewhere, Claude's form with that copy's address filled in.
 * https://claude.com/docs/connectors/building/directory-vs-custom
 */
export const addToClaudeUrl = (host: string = window.location.hostname): string =>
  host === 'app.fieldcompass.org'
    ? 'https://claude.ai/directory/connectors/fieldcompass'
    : 'https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Field%20Compass' +
      `&connectorUrl=${encodeURIComponent(mcpServerUrl())}`;
