import { useEffect, useState } from 'react';
import { getOutlierLimits, OutlierLimits, OutlierSettings } from '../services/outlierLimitsApi';

// Long enough to tick a few questions or type a threshold in one go.
const SETTLE_MS = 400;

/**
 * What the outlier check does under the settings on the page, saved or not.
 * What the settings before did stays until the new answer is in; null when
 * there is none, since the settings work without it.
 */
export const useOutlierLimits = (surveyId: string, on: boolean, settings: OutlierSettings): OutlierLimits | null => {
  const [found, setFound] = useState<OutlierLimits | null>(null);
  const asked = on && settings.outlier_variables.length > 0 ? JSON.stringify(settings) : null;

  useEffect(() => setFound(null), [surveyId]);

  useEffect(() => {
    if (!asked) return;
    let current = true;
    const timer = window.setTimeout(() => {
      getOutlierLimits(surveyId, JSON.parse(asked)).then(
        (limits) => current && setFound(limits),
        () => current && setFound(null)
      );
    }, SETTLE_MS);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [surveyId, asked]);

  return found;
};
