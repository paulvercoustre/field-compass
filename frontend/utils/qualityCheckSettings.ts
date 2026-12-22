/**
 * The quality checks a survey's settings page edits: what a new survey starts
 * with, and which keys each section of the page saves.
 */

export const GENERAL_FLAG_KEYS = [
  'flag_out_of_period',
  'flag_weekend',
  'weekend_days',
  'flag_office_hours',
  'office_hours_start',
  'office_hours_end',
  'flag_sampling_frame',
  'flag_dk_percentage',
  'dk_percentage_threshold',
  'flag_empty_percentage',
  'empty_percentage_threshold',
] as const;
/** Whether a setting is unchanged; lists compare as sets, so the order days were ticked in doesn't count. */
export const sameSetting = (a: unknown, b: unknown) =>
  Array.isArray(a) && Array.isArray(b) ? JSON.stringify([...a].sort()) === JSON.stringify([...b].sort()) : a === b;
export const OUTLIER_KEYS = [
  'flag_outliers',
  'outlier_variables',
  'outlier_log_transform_variables',
  'outlier_method',
  'outlier_threshold',
] as const;

/**
 * A new survey's quality checks; also what an unsaved key falls back to.
 * No weekend days: they come from the survey's data when the check is turned
 * on (Friday in Afghanistan, Friday and Saturday in much of the Middle East).
 * Outlier limits are set from each question's answers; IQR × 3, for someone
 * who picks a method, flags numbers far out, not a few percent of any skewed answer.
 */
export const DEFAULT_QUALITY_CHECKS = {
  flag_out_of_period: false,
  flag_weekend: false,
  weekend_days: [] as number[],
  flag_office_hours: false,
  office_hours_start: '08:00',
  office_hours_end: '17:00',
  flag_sampling_frame: false,
  flag_outliers: false,
  outlier_variables: [] as string[],
  outlier_log_transform_variables: [] as string[],
  outlier_method: 'auto' as 'auto' | 'iqr' | 'mad' | 'zscore',
  outlier_threshold: 3,
  flag_dk_percentage: false,
  dk_percentage_threshold: 50,
  flag_empty_percentage: false,
  empty_percentage_threshold: 50,
  flag_llm_qualitative: false,
  llm_qualitative_fields: [] as string[],
  llm_check_types: ['content_quality', 'relevance', 'completeness'] as Array<
    'content_quality' | 'relevance' | 'completeness'
  >,
};

export const pick = <T extends object, K extends keyof T>(obj: T, keys: readonly K[]): Pick<T, K> =>
  Object.fromEntries(keys.map((key) => [key, obj[key]])) as Pick<T, K>;

export type QualityChecksForm = typeof DEFAULT_QUALITY_CHECKS;

interface StoredChecks {
  quality_checks?: Partial<Record<keyof QualityChecksForm, unknown>>;
  global_parameters?: { min_survey_duration_minutes?: number | null; max_survey_duration_minutes?: number | null };
}

/** Whether a stored config turns any built-in check on: backend/services/survey_config.built_in_checks. */
export const builtInCheckOn = (configData: StoredChecks | undefined | null): boolean => {
  const qc = configData?.quality_checks ?? {};
  const gp = configData?.global_parameters ?? {};
  const listed = (value: unknown) => Array.isArray(value) && value.length > 0;
  return Boolean(
    qc.flag_out_of_period ||
    qc.flag_weekend ||
    qc.flag_office_hours ||
    gp.min_survey_duration_minutes != null ||
    gp.max_survey_duration_minutes != null ||
    qc.flag_dk_percentage ||
    qc.flag_empty_percentage ||
    (qc.flag_outliers && listed(qc.outlier_variables)) ||
    qc.flag_sampling_frame ||
    (qc.flag_llm_qualitative && listed(qc.llm_qualitative_fields))
  );
};

/**
 * A survey's stored quality checks as the page edits them. What isn't stored
 * falls back to DEFAULT_QUALITY_CHECKS, except for a check turned on before
 * its value was stored: that one has always read Saturday and Sunday, or
 * IQR × 1.5 (services/survey_config.py), so it shows what it does. An outlier
 * check that is off and only has the defaults of before automatic limits
 * starts from those limits (outlier_method_to_turn_on there).
 */
export const readQualityChecks = (stored: Partial<QualityChecksForm> | undefined | null): QualityChecksForm => {
  const saved = stored ?? {};
  const read = Object.fromEntries(
    (Object.keys(DEFAULT_QUALITY_CHECKS) as Array<keyof QualityChecksForm>).map((key) => [
      key,
      saved[key] ?? DEFAULT_QUALITY_CHECKS[key],
    ])
  ) as QualityChecksForm;
  if (saved.weekend_days == null && saved.flag_weekend) read.weekend_days = [5, 6];
  if (saved.flag_outliers) {
    read.outlier_method = saved.outlier_method ?? 'iqr';
    read.outlier_threshold = saved.outlier_threshold ?? 1.5;
  } else if (
    read.outlier_method === 'iqr' &&
    [1.5, 3].includes(read.outlier_threshold) &&
    read.outlier_log_transform_variables.length === 0
  ) {
    read.outlier_method = 'auto';
    read.outlier_threshold = DEFAULT_QUALITY_CHECKS.outlier_threshold;
  }
  return read;
};
