import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { addSampleSurvey } from '../../services/progressApi';
import Button from '../ui/Button';

/**
 * For someone without a Kobo project at hand: a sample survey of made-up
 * submissions, with problems for the checks to find, opened straight away.
 */
const TrySampleSurvey: React.FC = () => {
  const { refreshSurveys, setSelectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const tryIt = async () => {
    setBusy(true);
    setError(null);
    try {
      const added = await addSampleSurvey();
      const survey = (await refreshSurveys()).find((s) => s.survey_id === added.survey_id);
      if (survey) {
        setSelectedSurvey(survey);
        navigate({ view: 'dashboard', survey });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not add the sample survey.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-3 rounded-xl border border-dashed border-gray-300 px-6 py-4 dark:border-gray-700">
      <div className="min-w-0 flex-[1_1_16rem]">
        <p className="text-sm font-semibold text-gray-900 dark:text-white">No Kobo project at hand?</p>
        <p className="mt-0.5 text-sm text-gray-600 dark:text-gray-400">
          Try everything on a sample survey: submissions from a household survey (not real answers), with problems for
          the checks to find.
        </p>
        {error && (
          <p role="alert" className="mt-2 text-sm text-red-600 dark:text-red-400">
            {error}
          </p>
        )}
      </div>
      <Button onClick={tryIt} loading={busy}>
        Try a sample survey
      </Button>
    </div>
  );
};

export default TrySampleSurvey;
