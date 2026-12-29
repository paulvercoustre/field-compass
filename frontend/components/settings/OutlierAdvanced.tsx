import React from 'react';
import { QualityChecksForm } from '../../utils/qualityCheckSettings';

type Method = QualityChecksForm['outlier_method'];

interface MethodGuide {
  name: string;
  /** How it measures, in a sentence. */
  how: string;
  /** When to pick it, and what to watch for. */
  when: string;
}

const AUTOMATIC: MethodGuide = {
  name: 'Automatic (recommended)',
  how: 'IQR × 3, on a log scale for questions with a long tail, such as incomes.',
  when: 'Suits most surveys. Nothing to set.',
};

/**
 * The methods with a threshold. Each starts at 3, "far out": IQR × 1.5 flags a
 * few percent of any skewed answer, and a z-score of 2 about 5% of good ones.
 */
export const METHODS: Record<Exclude<Method, 'auto'>, MethodGuide & { short: string; threshold: string }> = {
  iqr: {
    name: 'IQR (interquartile range)',
    short: 'IQR',
    how: 'Distance from the middle half of the answers.',
    when: 'A good general choice: a few extreme numbers barely move the limits.',
    threshold: '3 flags only far-out numbers; 1.5, the textbook value, flags many more.',
  },
  mad: {
    name: 'MAD (median absolute deviation)',
    short: 'MAD',
    how: 'Distance from the median.',
    when: 'Holds up even when many answers are wrong. Strict on skewed numbers: use a log scale for those.',
    threshold: '3 to 3.5 is usual; lower flags more.',
  },
  zscore: {
    name: 'Z-score',
    short: 'Z-score',
    how: 'Distance from the average, in standard deviations.',
    when: 'Only for numbers spread evenly around an average, such as heights. One huge typo stretches the limits and can hide others.',
    threshold: '3 is usual; 2 flags about 5% of answers even when nothing is wrong.',
  },
};
const STARTING_THRESHOLD = 3;

interface OutlierAdvancedProps {
  checks: QualityChecksForm;
  setChecks: React.Dispatch<React.SetStateAction<QualityChecksForm>>;
  canEdit: boolean;
}

const LINK = 'font-medium text-indigo-700 hover:underline dark:text-indigo-300';

/** The outlier check's method, threshold and log scale, with what each is good for. */
const OutlierAdvanced: React.FC<OutlierAdvancedProps> = ({ checks, setChecks, canEdit }) => {
  const guides: [Method, MethodGuide][] = [
    ['auto', AUTOMATIC],
    ...(Object.entries(METHODS) as [Method, MethodGuide][]),
  ];
  const method = checks.outlier_method === 'auto' ? null : METHODS[checks.outlier_method];
  const onLogScale = checks.outlier_log_transform_variables;

  return (
    <div className="mt-3 space-y-4">
      <fieldset disabled={!canEdit}>
        <legend className="mb-2 text-sm font-medium text-gray-700 dark:text-gray-300">Method</legend>
        <div className="grid gap-2 sm:grid-cols-2">
          {guides.map(([value, guide]) => {
            const chosen = checks.outlier_method === value;
            return (
              <label
                key={value}
                className={`flex items-start gap-2 rounded-md border p-3 ${canEdit ? 'cursor-pointer' : ''} ${
                  chosen
                    ? 'border-indigo-600 bg-indigo-50/50 dark:border-indigo-400 dark:bg-indigo-950/30'
                    : 'border-gray-200 dark:border-gray-700'
                }`}
              >
                <input
                  type="radio"
                  name="outlier-method"
                  value={value}
                  checked={chosen}
                  aria-label={guide.name}
                  aria-describedby={`outlier-method-${value}`}
                  onChange={() =>
                    setChecks({ ...checks, outlier_method: value, outlier_threshold: STARTING_THRESHOLD })
                  }
                  className="mt-0.5 h-4 w-4 border-gray-300 text-indigo-600 focus:ring-indigo-600 dark:border-gray-600 dark:bg-gray-700"
                />
                <span id={`outlier-method-${value}`} className="text-xs text-gray-500 dark:text-gray-400">
                  <span className="block text-sm font-medium text-gray-900 dark:text-white">{guide.name}</span>
                  <span className="mt-0.5 block">{guide.how}</span>
                  <span className="mt-1 block">{guide.when}</span>
                </span>
              </label>
            );
          })}
        </div>
      </fieldset>

      {method && (
        <>
          <div>
            <label
              htmlFor="outlier-threshold"
              className="mb-1.5 block text-sm font-medium text-gray-700 dark:text-gray-300"
            >
              Threshold
            </label>
            <div className="flex items-center gap-3">
              <input
                id="outlier-threshold"
                type="number"
                step="0.5"
                min="0.1"
                max="100"
                disabled={!canEdit}
                value={checks.outlier_threshold}
                aria-describedby="outlier-threshold-help"
                onChange={(e) =>
                  setChecks({
                    ...checks,
                    outlier_threshold: Math.min(parseFloat(e.target.value) || STARTING_THRESHOLD, 100),
                  })
                }
                className="w-24 rounded border border-gray-300 bg-white px-2 py-1 text-sm text-gray-900 dark:border-gray-600 dark:bg-gray-700 dark:text-white"
              />
              <p id="outlier-threshold-help" className="text-xs text-gray-500 dark:text-gray-400">
                {method.threshold}
              </p>
            </div>
          </div>

          <div>
            <p className="text-sm font-medium text-gray-700 dark:text-gray-300">Log scale</p>
            <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
              For numbers with a long tail, such as incomes or land area: most are small and a few are far larger. A log
              scale keeps ordinary large answers from being flagged and finds answers that are far too small.
              {canEdit && ' Tick “Log scale” beside a question above.'}
            </p>
            {canEdit && checks.outlier_variables.length > 1 && (
              <p className="mt-1.5 flex gap-3 text-xs">
                {onLogScale.length < checks.outlier_variables.length && (
                  <button
                    type="button"
                    onClick={() =>
                      setChecks({ ...checks, outlier_log_transform_variables: [...checks.outlier_variables] })
                    }
                    className={LINK}
                  >
                    Use for all
                  </button>
                )}
                {onLogScale.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setChecks({ ...checks, outlier_log_transform_variables: [] })}
                    className={LINK}
                  >
                    Use for none
                  </button>
                )}
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
};

export default OutlierAdvanced;
