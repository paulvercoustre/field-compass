import React from 'react';
import { useOutlierLimits } from '../../hooks/useOutlierLimits';
import { OutlierLimits, QuestionLimits } from '../../services/outlierLimitsApi';
import { number } from '../../utils/findings';
import { QualityChecksForm } from '../../utils/qualityCheckSettings';
import AnswerDistribution from './AnswerDistribution';
import { OUTLIER_NAME } from '../../utils/issueNames';
import OutlierAdvanced, { METHODS } from './OutlierAdvanced';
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

const CHECKBOX =
  'h-4 w-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700';
const LINK = 'font-medium text-indigo-700 hover:underline dark:text-indigo-300';

const submissions = (count: number) => `${number(count)} submission${count === 1 ? '' : 's'}`;

/** A question's limits in a line: "Flags below 2,232 (except 0) or above 8,355,421 · 9 submissions". */
const limitsText = (limits: QuestionLimits, truncated: boolean): string => {
  if (limits.no_limits === 'few_answers') return 'Not checked yet: needs at least 30 answers.';
  if (limits.no_limits === 'same_answers') return 'Not checked: most answers are the same number.';
  const sides = [
    limits.lower !== null && `below ${number(limits.lower)}${limits.zero_allowed ? ' (except 0)' : ''}`,
    limits.upper !== null && `above ${number(limits.upper)}`,
  ].filter(Boolean);
  const count = `${truncated ? 'at least ' : ''}${submissions(limits.flagged)}`;
  const early = limits.early ? ' · early estimate, may still move' : '';
  return `Flags ${sides.join(' or ')} · ${count}${early}`;
};

/** How much the check flags in all, to compare settings by. */
const totalText = (found: OutlierLimits): string =>
  `${found.truncated ? 'At least ' : ''}${number(found.submissions_flagged)} of ${submissions(found.submissions)} flagged with these settings.`;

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
  const ticked = checks.outlier_variables;
  const onLogScale = checks.outlier_log_transform_variables;
  const found = useOutlierLimits(surveyId, checks.flag_outliers, {
    outlier_variables: ticked,
    outlier_method: checks.outlier_method,
    outlier_threshold: checks.outlier_threshold,
    outlier_log_transform_variables: onLogScale,
  });
  const limitsOf = (name: string) => found?.questions.find((q) => q.name === name);
  const method = checks.outlier_method === 'auto' ? null : METHODS[checks.outlier_method];

  const tick = (name: string, on: boolean) =>
    setChecks({
      ...checks,
      outlier_variables: on ? [...ticked, name] : ticked.filter((v) => v !== name),
      outlier_log_transform_variables: on ? onLogScale : onLogScale.filter((v) => v !== name),
    });
  const setLogScale = (name: string, on: boolean) =>
    setChecks({
      ...checks,
      outlier_log_transform_variables: on ? [...onLogScale, name] : onLogScale.filter((v) => v !== name),
    });

  const question = (name: string) => {
    const label = questionLabel(name);
    const limits = ticked.includes(name) ? limitsOf(name) : undefined;
    return (
      <span className="min-w-0 flex-1">
        <span className="text-sm text-gray-700 dark:text-gray-300">{label || name}</span>
        {label && <span className="text-xs text-gray-500"> ({name})</span>}
        {limits && (
          <span className="block text-xs text-gray-500 dark:text-gray-400">
            {limitsText(limits, found?.truncated ?? false)}
          </span>
        )}
      </span>
    );
  };

  /** The question's answers and limits, outside its label: a tap there would untick it. */
  const distribution = (name: string) => {
    const limits = ticked.includes(name) ? limitsOf(name) : undefined;
    return limits && <AnswerDistribution label={questionLabel(name) || name} limits={limits} />;
  };

  return (
    <section className="bg-white dark:bg-gray-900 p-5 rounded-xl border border-gray-200 dark:border-gray-800 shadow-card">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-base font-semibold tracking-tight text-gray-900 dark:text-white">{OUTLIER_NAME}</h2>
        {!controls.dirty && <SavedNote at={savedAt} className="ml-auto" />}
      </div>
      <div className="space-y-6">
        <div className="space-y-2">
          <label className="flex items-center gap-3 text-sm font-medium text-gray-900 dark:text-white">
            <input
              type="checkbox"
              disabled={!canEdit}
              checked={checks.flag_outliers}
              onChange={(e) => setChecks({ ...checks, flag_outliers: e.target.checked })}
              className={CHECKBOX}
            />
            Flag numbers far from the rest
          </label>

          {checks.flag_outliers && (
            <div className="ml-7 p-3 bg-white dark:bg-gray-800 rounded border border-gray-200 dark:border-gray-700 space-y-4">
              <div>
                <div className="mb-2 flex items-center justify-between gap-2">
                  <p id="outlier-variables" className="text-sm font-medium text-gray-700 dark:text-gray-300">
                    Questions to check
                  </p>
                  {canEdit && numericVariables.length > 1 && (
                    <div className="flex items-center gap-2 text-xs">
                      {ticked.length < numericVariables.length && (
                        <button
                          type="button"
                          onClick={() => setChecks({ ...checks, outlier_variables: [...numericVariables] })}
                          className={LINK}
                        >
                          Select all
                        </button>
                      )}
                      {ticked.length > 0 && (
                        <button
                          type="button"
                          onClick={() =>
                            setChecks({ ...checks, outlier_variables: [], outlier_log_transform_variables: [] })
                          }
                          className={LINK}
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
                    className="space-y-2 max-h-[36rem] overflow-y-auto border border-gray-200 dark:border-gray-600 rounded p-2"
                  >
                    {numericVariables.map((name) => (
                      <div key={name}>
                        <div className="flex items-center gap-3 rounded p-1 hover:bg-gray-50 dark:hover:bg-gray-700">
                          <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
                            <input
                              type="checkbox"
                              checked={ticked.includes(name)}
                              onChange={(e) => tick(name, e.target.checked)}
                              className={CHECKBOX}
                            />
                            {question(name)}
                          </label>
                          {method && ticked.includes(name) && (
                            <label className="flex flex-shrink-0 cursor-pointer items-center gap-1.5 text-xs text-gray-600 dark:text-gray-400">
                              <input
                                type="checkbox"
                                aria-label={`Log scale for ${questionLabel(name) || name}`}
                                checked={onLogScale.includes(name)}
                                onChange={(e) => setLogScale(name, e.target.checked)}
                                className={CHECKBOX}
                              />
                              Log scale
                            </label>
                          )}
                        </div>
                        {distribution(name)}
                      </div>
                    ))}
                    {numericVariables.length === 0 && (
                      <p className="text-xs text-gray-500 dark:text-gray-400">
                        No number questions in this survey's form.
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="space-y-1">
                    {ticked.map((name) => (
                      <div key={name}>
                        <div className="flex items-center gap-3">
                          {question(name)}
                          {method && onLogScale.includes(name) && (
                            <span className="text-xs text-gray-500 dark:text-gray-400">Log scale</span>
                          )}
                        </div>
                        {distribution(name)}
                      </div>
                    ))}
                    {ticked.length === 0 && (
                      <span className="text-xs text-gray-500 dark:text-gray-400">No questions selected</span>
                    )}
                  </div>
                )}
              </div>

              <div className="space-y-1 text-sm text-gray-700 dark:text-gray-300">
                {found && ticked.length > 0 && <p>{totalText(found)}</p>}
                {method ? (
                  <p>
                    Limits use {method.short} × {checks.outlier_threshold}.{' '}
                    {canEdit && (
                      <button
                        type="button"
                        onClick={() => setChecks({ ...checks, outlier_method: 'auto' })}
                        className={LINK}
                      >
                        Use automatic limits
                      </button>
                    )}
                  </p>
                ) : (
                  <p className="text-xs text-gray-500 dark:text-gray-400">
                    Limits are set from each question’s answers, and updated as more come in.
                  </p>
                )}
              </div>

              <details className="border-t border-gray-100 pt-3 dark:border-gray-700">
                <summary className="cursor-pointer text-sm font-medium text-gray-700 dark:text-gray-300">
                  Advanced
                  <span className="ml-2 font-normal text-gray-500 dark:text-gray-400">
                    Choose the method and threshold yourself
                  </span>
                </summary>
                <OutlierAdvanced checks={checks} setChecks={setChecks} canEdit={canEdit} />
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
