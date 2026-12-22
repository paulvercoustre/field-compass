import { useEffect, useState } from 'react';
import { getOutlierLimits, OutlierSettings, QuestionLimits } from '../services/outlierLimitsApi';

// Long enough to tick a few questions or type a threshold in one go.
const SETTLE_MS = 400;

interface Limits {
  byName: Record<string, QuestionLimits>;
  /** Not every submission was counted: the counts are at least that many. */
  truncated: boolean;
}

const NONE: Limits = { byName: {}, truncated: false };

/**
 * Each question's outlier limits under the settings on the page, saved or not,
 * by name. Those of the settings before stay until the new ones are in; empty
 * when the limits can't be read, since the settings work without them.
 */
export const useOutlierLimits = (surveyId: string, on: boolean, settings: OutlierSettings): Limits => {
  const [limits, setLimits] = useState<Limits>(NONE);
  const asked = on && settings.outlier_variables.length > 0 ? JSON.stringify(settings) : null;

  useEffect(() => setLimits(NONE), [surveyId]);

  useEffect(() => {
    if (!asked) return;
    let current = true;
    const timer = window.setTimeout(() => {
      getOutlierLimits(surveyId, JSON.parse(asked)).then(
        (found) =>
          current &&
          setLimits({
            byName: Object.fromEntries(found.questions.map((q) => [q.name, q])),
            truncated: found.truncated,
          }),
        () => current && setLimits(NONE)
      );
    }, SETTLE_MS);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [surveyId, asked]);

  return limits;
};
