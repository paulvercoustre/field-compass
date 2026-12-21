import React from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';

/**
 * Along the top of a sample survey's pages: its submissions are made up, and
 * what is decided here stays here. Says how to start on real data.
 */
const SampleSurveyBanner: React.FC = () => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  if (!selectedSurvey?.is_sample) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-amber-200 bg-amber-50 px-6 py-2 text-[13px] text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
      <p>
        <span className="font-semibold">Sample survey.</span> Its submissions are made up, and what you approve or flag
        here stays here: nothing goes to Kobo.
      </p>
      <button
        type="button"
        onClick={() => navigate({ view: 'createSurvey' })}
        className="font-medium underline underline-offset-2 hover:no-underline"
      >
        Add a survey from Kobo
      </button>
    </div>
  );
};

export default SampleSurveyBanner;
