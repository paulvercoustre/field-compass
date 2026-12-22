import React from 'react';
import { useOutlierLimits } from '../../hooks/useOutlierLimits';
import { QuestionLimits } from '../../services/outlierLimitsApi';
import { number } from '../../utils/findings';
import { QualityChecksForm } from '../../utils/qualityCheckSettings';
import { SavedNote, SectionActions, SectionControls } from './SectionControls';

interface OutlierChecksSectionProps {
  surveyId: string;
  checks: QualityChecksForm;
  setChecks: React.Dispatch<React.SetStateAction<QualityChecksForm>>;
  /** Numeric questions that can be checked for outliers. */
  numericVariables: string[];
  questionLabel: (name: string) => string | null;
  canEdit: boolean;
  controls: SectionControls;
  savedAt?: Date;
}

type Method = QualityChecksForm['outlier_method'];

// IQR × 3, "far out": 1.5 flags a few percent of any skewed answer.
const METHODS: Record<Exclude<Method, 'auto'>, { name: string; short: string; threshold: number; help: string }> = {
  iqr: {
    name: 'IQR (Interquartile Range)',
    short: 'IQR',
    threshold: 3,
    help: 'Multiplier of the interquartile range. 3 flags numbers far out; 1.5 flags more.',
  },
  mad: {
    name: 'MAD (Median Absolute Deviation)',
    short: 'MAD',
    threshold: 3,
    help: 'Distance from the median, in median absolute deviations. 3 is standard.',
  },
  zscore: {
    name: 'Z-Score',
    short: 'Z-score',
    threshold: 2,
    help: 'Distance from the mean, in standard deviations. 2 is moderate, 3 flags fewer.',
  },
};
const AUTOMATIC = 'Automatic (recommended)';

/** A question's limits in a line: "Flags below 2,232 (except 0) or above 8,355,421 · 9 submissions". */
const limitsText = (limits: QuestionLimits, truncated: boolean): string => {
  if (limits.no_limits === 'few_answers') return 'Not checked yet: it needs at least 30 answers.';
  if (limits.no_limits === 'same_answers') return 'Not checked: most answers are the same number.';
  const sides = [
    limits.lower !== null && `below ${number(limits.lower)}${limits.zero_allowed ? ' (except 0)' : ''}`,
    limits.upper !== null && `above ${number(limits.upper)}`,
  ].filter(Boolean);
  return `Flags ${sides.join(' or ')} · ${truncated ? 'at least ' : ''}${number(limits.flagged)} submission${limits.flagged === 1 ? '' : 's'}`;
};

const LimitsLine: React.FC<{ limits: QuestionLimits | undefined; truncated: boolean }> = ({ limits, truncated }) =>
  limits ? (
    <span className="block text-xs text-gray-500 dark:text-gray-400">{limitsText(limits, truncated)}</span>
  ) : null;

/** Which numeric answers are flagged as outliers, with each question's limits. */
const OutlierChecksSection: React.FC<OutlierChecksSectionProps> = ({
  surveyId,
  checks,
  setChecks,
  numericVariables,
  questionLabel,
  canEdit,
  controls,
  savedAt,
}) => {
  const limits = useOutlierLimits(surveyId, checks.flag_outliers, {
    outlier_variables: checks.outlier_variables,
    outlier_method: checks.outlier_method,
    outlier_threshold: checks.outlier_threshold,
    outlier_log_transform_variables: checks.outlier_log_transform_variables,
  });
  const method = checks.outlier_method === 'auto' ? null : METHODS[checks.outlier_method];

  return (
    <section className="bg-white dark:bg-gray-900 p-5 rounded-xl border border-gray-200 dark:border-gray-800 shadow-card">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">Outlier checks</h2>
        {!controls.dirty && <SavedNote at={savedAt} className="ml-auto" />}
      </div>
      <div className="space-y-6">
        {/* Outlier Checks Flag */}
        <div className="space-y-2">
          <div className="flex items-start">
            <div className="flex h-5 items-center">
              <input
                id="outlier-enabled"
                type="checkbox"
                disabled={!canEdit}
                checked={checks.flag_outliers}
                onChange={(e) => setChecks({ ...checks, flag_outliers: e.target.checked })}
                className="h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
              />
            </div>
            <div className="ml-3">
              <label htmlFor="outlier-enabled" className="text-sm font-medium text-gray-900 dark:text-white">
                Flag outlier values
              </label>
            </div>
          </div>

          {checks.flag_outliers && (
            <div className="ml-7 p-3 bg-white dark:bg-gray-800 rounded border border-gray-200 dark:border-gray-700 space-y-4">
              {/* Variable Selection */}
              <div>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <p id="outlier-variables" className="block text-sm font-medium text-gray-700 dark:text-gray-300">
                    Questions to check
                  </p>
                  {canEdit && numericVariables.length > 1 && (
                    <div className="flex items-center gap-2 text-xs">
                      {checks.outlier_variables.length < numericVariables.length && (
                        <button
                          type="button"
                          onClick={() => setChecks({ ...checks, outlier_variables: [...numericVariables] })}
                          className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                        >
                          Select all
                        </button>
                      )}
                      {checks.outlier_variables.length > 0 && (
                        <button
                          type="button"
                          onClick={() =>
                            setChecks({ ...checks, outlier_variables: [], outlier_log_transform_variables: [] })
                          }
                          className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                        >
                          Unselect all
                        </button>
                      )}
                    </div>
                  )}
                </div>
                {canEdit ? (
                  <div
                    role="group"
                    aria-labelledby="outlier-variables"
                    className="space-y-2 max-h-72 overflow-y-auto border border-gray-200 dark:border-gray-600 rounded p-2"
                  >
                    {numericVariables.length > 0 ? (
                      numericVariables.map((variable) => (
                        <label
                          key={variable}
                          className="flex items-center space-x-2 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-700 p-1 rounded"
                        >
                          <input
                            type="checkbox"
                            checked={checks.outlier_variables.includes(variable)}
                            onChange={(e) => {
                              if (e.target.checked) {
                                setChecks({
                                  ...checks,
                                  outlier_variables: [...checks.outlier_variables, variable],
                                });
                              } else {
                                setChecks({
                                  ...checks,
                                  outlier_variables: checks.outlier_variables.filter((v) => v !== variable),
                                  outlier_log_transform_variables: checks.outlier_log_transform_variables.filter(
                                    (v) => v !== variable
                                  ),
                                });
                              }
                            }}
                            className="h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
                          />
                          <span>
                            <span className="text-sm text-gray-700 dark:text-gray-300">
                              {questionLabel(variable) || variable}
                            </span>{' '}
                            {questionLabel(variable) && <span className="text-xs text-gray-500">({variable})</span>}
                            {checks.outlier_variables.includes(variable) && (
                              <LimitsLine limits={limits.byName[variable]} truncated={limits.truncated} />
                            )}
                          </span>
                        </label>
                      ))
                    ) : (
                      <p className="text-xs text-gray-500 dark:text-gray-400">
                        No number questions in this survey's form.
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="space-y-1">
                    {checks.outlier_variables.length > 0 ? (
                      checks.outlier_variables.map((variable) => (
                        <div key={variable} className="text-sm text-gray-700 dark:text-gray-300">
                          {questionLabel(variable) || variable}
                          {questionLabel(variable) && <span className="text-xs text-gray-500"> ({variable})</span>}
                          <LimitsLine limits={limits.byName[variable]} truncated={limits.truncated} />
                        </div>
                      ))
                    ) : (
                      <span className="text-xs text-gray-500 dark:text-gray-400">No questions selected</span>
                    )}
                  </div>
                )}
              </div>

              {method ? (
                <p className="text-sm text-gray-700 dark:text-gray-300">
                  Limits use {method.short} × {checks.outlier_threshold}.{' '}
                  {canEdit && (
                    <button
                      type="button"
                      onClick={() => setChecks({ ...checks, outlier_method: 'auto' })}
                      className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                    >
                      Use automatic limits
                    </button>
                  )}
                </p>
              ) : (
                <p className="text-xs text-gray-500 dark:text-gray-400">
                  Limits are set from each question's own answers, and follow them as more come in.
                </p>
              )}

              <details className="border-t border-gray-100 pt-3 dark:border-gray-700">
                <summary className="cursor-pointer text-sm font-medium text-gray-700 dark:text-gray-300">
                  Advanced
                </summary>
                <div className="mt-3 space-y-4">
                  <div>
                    <label
                      htmlFor="outlier-method"
                      className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-2"
                    >
                      Detection method
                    </label>
                    {canEdit ? (
                      <select
                        id="outlier-method"
                        value={checks.outlier_method}
                        onChange={(e) => {
                          const chosen = e.target.value as Method;
                          setChecks({
                            ...checks,
                            outlier_method: chosen,
                            outlier_threshold: chosen === 'auto' ? checks.outlier_threshold : METHODS[chosen].threshold,
                          });
                        }}
                        className="w-full px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                      >
                        <option value="auto">{AUTOMATIC}</option>
                        {Object.entries(METHODS).map(([value, { name }]) => (
                          <option key={value} value={value}>
                            {name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <span className="text-sm text-gray-700 dark:text-gray-300">{method?.name ?? AUTOMATIC}</span>
                    )}
                  </div>

                  {method && (
                    <div>
                      <label
                        htmlFor="outlier-threshold"
                        className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5"
                      >
                        Threshold
                      </label>
                      {canEdit ? (
                        <input
                          id="outlier-threshold"
                          type="number"
                          step="0.1"
                          min="0.1"
                          value={checks.outlier_threshold}
                          onChange={(e) =>
                            setChecks({
                              ...checks,
                              outlier_threshold: parseFloat(e.target.value) || 3,
                            })
                          }
                          className="w-full px-2 py-1 text-sm border border-gray-300 dark:border-gray-600 rounded bg-white dark:bg-gray-700 text-gray-900 dark:text-white"
                        />
                      ) : (
                        <span className="text-sm text-gray-700 dark:text-gray-300">{checks.outlier_threshold}</span>
                      )}
                      <p className="text-xs text-gray-500 dark:text-gray-400 mt-1">{method.help}</p>
                    </div>
                  )}

                  {/* Log transform per variable */}
                  {method && checks.outlier_variables.length > 0 && (
                    <div>
                      <div className="mb-2 flex items-center justify-between gap-2">
                        <p id="outlier-log" className="block text-sm font-medium text-gray-700 dark:text-gray-300">
                          Log transform (signed)
                        </p>
                        {canEdit && checks.outlier_variables.length > 1 && (
                          <div className="flex items-center gap-2 text-xs">
                            {checks.outlier_log_transform_variables.length < checks.outlier_variables.length && (
                              <button
                                type="button"
                                onClick={() =>
                                  setChecks({
                                    ...checks,
                                    outlier_log_transform_variables: [...checks.outlier_variables],
                                  })
                                }
                                className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                              >
                                Select all
                              </button>
                            )}
                            {checks.outlier_log_transform_variables.length > 0 && (
                              <button
                                type="button"
                                onClick={() => setChecks({ ...checks, outlier_log_transform_variables: [] })}
                                className="font-medium text-indigo-700 hover:underline dark:text-indigo-300"
                              >
                                Unselect all
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                      <p className="text-xs text-gray-500 dark:text-gray-400 mb-2">
                        For numbers with a long tail, such as incomes: sign(x) × log(1 + |x|)
                      </p>
                      {canEdit ? (
                        <div role="group" aria-labelledby="outlier-log" className="space-y-2">
                          {checks.outlier_variables.map((variable) => (
                            <label
                              key={variable}
                              className="flex items-center space-x-2 cursor-pointer hover:bg-gray-50 dark:hover:bg-gray-700 p-1 rounded"
                            >
                              <input
                                type="checkbox"
                                checked={checks.outlier_log_transform_variables.includes(variable)}
                                onChange={(e) => {
                                  if (e.target.checked) {
                                    setChecks({
                                      ...checks,
                                      outlier_log_transform_variables: [
                                        ...checks.outlier_log_transform_variables,
                                        variable,
                                      ],
                                    });
                                  } else {
                                    setChecks({
                                      ...checks,
                                      outlier_log_transform_variables: checks.outlier_log_transform_variables.filter(
                                        (v) => v !== variable
                                      ),
                                    });
                                  }
                                }}
                                className="h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
                              />
                              <span className="text-sm text-gray-700 dark:text-gray-300">
                                {questionLabel(variable) || variable}
                              </span>
                              {questionLabel(variable) && <span className="text-xs text-gray-500">({variable})</span>}
                            </label>
                          ))}
                        </div>
                      ) : (
                        <div className="space-y-1">
                          {checks.outlier_log_transform_variables.length > 0 ? (
                            checks.outlier_log_transform_variables.map((variable) => (
                              <span
                                key={variable}
                                className="inline-block mr-2 mb-1 px-2 py-1 text-xs bg-amber-100 text-amber-800 rounded dark:bg-amber-900 dark:text-amber-200"
                              >
                                {questionLabel(variable) || variable}
                                {questionLabel(variable) && <span className="opacity-70"> ({variable})</span>} (log)
                              </span>
                            ))
                          ) : (
                            <span className="text-xs text-gray-500 dark:text-gray-400">None</span>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </details>
            </div>
          )}
        </div>
        {canEdit && controls.dirty && <SectionActions controls={controls} className="pt-4" />}
      </div>
    </section>
  );
};

export default OutlierChecksSection;
