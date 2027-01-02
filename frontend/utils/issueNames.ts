/**
 * Readable names for issue check IDs, so charts and submissions never show
 * `duration_too_short` or `qual_relevance` to a reviewer.
 *
 * AI findings are named for what is wrong with the answer, and grouped under
 * "AI review" so the source of a flag is always visible.
 */

const AI_REVIEW = 'AI review';

/** What each AI review finding type means (see ai_service.py for the definitions given to the model). */
const AI_FINDING_NAMES: Record<string, string> = {
  content_quality: 'Unreadable answer',
  relevance: 'Off-topic answer',
  completeness: 'Too vague to use',
};

/** The check that compares a number with the other interviews' answers. */
export const OUTLIER_NAME = 'Number far from the rest';

// The server writes the same names (backend/services/check_names.py); a test there keeps the two alike.
const GENERAL_CHECK_NAMES: Record<string, string> = {
  missing_uuid: 'Missing submission ID',
  missing_enumerator: 'Missing enumerator',
  date_out_of_range: 'Interview date outside collection period',
  interview_on_weekend: 'Interview on a weekend',
  interview_out_of_office_hours: 'Interview outside office hours',
  dk_percentage_high: 'Many “don’t know” answers',
  empty_percentage_high: 'Many empty answers',
  duration_too_short: 'Interview too short',
  duration_too_long: 'Interview too long',
  sampling_frame_mismatch: 'Group not in targets file',
  strata_value_not_in_form: 'Answer not among the question’s options',
  // Built-in checks that write several issues have a key of their own.
  outliers: OUTLIER_NAME,
  sampling: 'Outside the collection targets',
  ai_review: 'AI review',
  audio_no_speech: 'Recording has no speech',
  audio_language_mismatch: 'Answer in another language',
};

// Custom checks' names by check id, scoped per survey so two surveys' ids
// never mix, with an unscoped fallback when called without a survey context.
const namesBySurvey = new Map<string, Map<string, string>>();
const unscopedNames = new Map<string, string>();
let currentSurveyId: string | null = null;

/** Name custom checks wherever their flags appear. */
export const rememberCheckNames = (names: Record<string, string> | undefined | null, surveyId?: string): void => {
  if (surveyId) {
    currentSurveyId = surveyId;
    const map = new Map<string, string>();
    for (const [check, name] of Object.entries(names ?? {})) {
      if (check && name) map.set(check, name);
    }
    namesBySurvey.set(surveyId, map);
    return;
  }
  for (const [check, name] of Object.entries(names ?? {})) {
    if (check && name) unscopedNames.set(check, name);
  }
};

export const clearCheckNames = (): void => {
  namesBySurvey.clear();
  unscopedNames.clear();
  currentSurveyId = null;
};

const humanize = (id: string): string => {
  const text = id.replace(/_/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
};

const isAiReviewCheck = (check: string): boolean => check.startsWith('qual_');

/** The finding's own name, without the "AI review" source, for use inside the AI review section. */
export const aiFindingName = (check: string): string => {
  const type = check.replace(/^qual_/, '');
  return AI_FINDING_NAMES[type] ?? humanize(type);
};

/**
 * A check ID as a reviewer should read it, with its source where that is not
 * obvious. `questionLabel` names an outlier's question by its text.
 */
export const issueName = (
  check: string,
  questionLabel?: (name: string) => string,
  checkNames?: Record<string, string> | null
): string => {
  if (isAiReviewCheck(check)) return `${AI_REVIEW} · ${aiFindingName(check)}`;
  if (check.startsWith('outlier_')) {
    const name = check.replace(/^outlier_/, '');
    return `${OUTLIER_NAME} · ${questionLabel ? questionLabel(name) : name}`;
  }
  return (
    GENERAL_CHECK_NAMES[check] ??
    checkNames?.[check] ??
    (currentSurveyId ? namesBySurvey.get(currentSurveyId)?.get(check) : undefined) ??
    unscopedNames.get(check) ??
    humanize(check)
  );
};
