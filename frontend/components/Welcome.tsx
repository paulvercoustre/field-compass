import React, { useEffect, useState } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { useSurvey } from '../contexts/SurveyContext';
import { getSurveysToReview } from '../services/progressApi';
import { LogoTile } from './ui/Logo';
import Button from './ui/Button';
import { ChevronDownIcon, PlusIcon } from './ui/icons';
import { SampleChip } from './onboarding/SampleLabel';
import { useNewSurvey } from './SurveyList';

/**
 * Signed in with no survey open: a greeting, and the surveys to choose from,
 * each with what waits there. None is opened for the person: numbers read in
 * the wrong survey cost more than a tap (SurveyContext).
 */
const Welcome: React.FC<{ onAddSurvey: () => void }> = ({ onAddSurvey }) => {
  const { user } = useAuth();
  const { surveys, setSelectedSurvey } = useSurvey();
  const newSurvey = useNewSurvey(onAddSurvey);
  const [toReview, setToReview] = useState<Record<string, number> | null>(null);

  useEffect(() => {
    let current = true;
    // Without the counts the surveys can still be opened: nothing to report.
    getSurveysToReview()
      .then((counts) => current && setToReview(counts))
      .catch(() => {});
    return () => {
      current = false;
    };
  }, []);

  const firstName = user?.full_name?.trim().split(/\s+/)[0];
  // A test copy is reached from the list of surveys, under the survey it copies.
  const ids = new Set(surveys.map((s) => s.survey_id));
  const shown = surveys.filter((s) => !(s.test_copy?.of && ids.has(s.test_copy.of)));

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex min-h-full max-w-xl flex-col justify-center px-4 py-10">
        <LogoTile size="lg" />
        <h1 className="mt-5 text-2xl font-semibold tracking-tight text-gray-900 dark:text-white">
          Welcome back{firstName ? `, ${firstName}` : ''}
        </h1>
        <p className="mt-1 text-base text-gray-600 dark:text-gray-400">Which survey do you want to look at?</p>

        <ul className="mt-6 divide-y divide-gray-200 overflow-hidden rounded-xl border border-gray-200 bg-white shadow-card dark:divide-gray-800 dark:border-gray-800 dark:bg-gray-900">
          {shown.map((survey) => {
            const count = toReview?.[survey.survey_id];
            return (
              <li key={survey.survey_id}>
                <button
                  type="button"
                  onClick={() => setSelectedSurvey(survey)}
                  className="flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left hover:bg-gray-50 dark:hover:bg-gray-800"
                >
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium text-gray-900 dark:text-white">
                        {survey.survey_name}
                      </span>
                      <span className="flex-shrink-0">
                        <SampleChip survey={survey} />
                      </span>
                    </span>
                    {/* The line is there before the count is, so nothing moves under the pointer. */}
                    <span className="tabular block min-h-5 text-[13px] text-gray-500 dark:text-gray-400">
                      {count === undefined
                        ? ''
                        : count > 0
                          ? `${count.toLocaleString()} to review`
                          : 'Nothing to review'}
                    </span>
                  </span>
                  <ChevronDownIcon className="h-4 w-4 flex-shrink-0 -rotate-90 text-gray-400" />
                </button>
              </li>
            );
          })}
        </ul>

        <div className="mt-4">
          <Button icon={<PlusIcon className="h-4 w-4" />} onClick={newSurvey}>
            New survey
          </Button>
        </div>
      </div>
    </div>
  );
};

export default Welcome;
