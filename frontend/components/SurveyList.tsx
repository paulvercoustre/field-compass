import React from 'react';
import { useActivity } from '../contexts/ActivityContext';
import { useSurvey } from '../contexts/SurveyContext';
import { useLeave } from '../contexts/UnsavedChangesContext';
import type { Survey } from '../services/progressApi';
import { forgetSurveyId } from '../utils/selectedSurveyStorage';
import { SampleChip } from './onboarding/SampleLabel';

const PermissionBadge: React.FC<{ permission?: string }> = ({ permission }) => {
  if (!permission || permission === 'owner' || permission === 'admin') return null;

  const colors =
    permission === 'editor'
      ? 'bg-sky-50 text-sky-700 ring-sky-600/15 dark:bg-sky-500/10 dark:text-sky-300 dark:ring-sky-400/20'
      : 'bg-gray-100 text-gray-600 ring-gray-500/15 dark:bg-gray-700/50 dark:text-gray-300 dark:ring-gray-400/20';

  return (
    <span className={`flex-shrink-0 rounded px-1.5 py-px text-xs font-medium ring-1 ring-inset ${colors}`}>
      {permission === 'editor' ? 'Editor' : 'Viewer'}
    </span>
  );
};

/** Each test copy right after the survey it copies; with the survey not in the list, where it was. */
const withCopies = (surveys: Survey[]): Survey[] => {
  const ids = new Set(surveys.map((s) => s.survey_id));
  const isNested = (s: Survey) => Boolean(s.test_copy?.of && ids.has(s.test_copy.of));
  return surveys
    .filter((s) => !isNested(s))
    .flatMap((s) => [
      s,
      ...surveys
        .filter((copy) => copy.test_copy?.of === s.survey_id)
        .sort((a, b) => (a.test_copy?.number ?? 0) - (b.test_copy?.number ?? 0)),
    ]);
};

/** Opens the page that adds a survey, with none selected. */
export const useNewSurvey = (onAddSurvey: () => void) => {
  const { setSelectedSurvey } = useSurvey();
  const { leave } = useLeave();
  return () =>
    leave(() => {
      // Clear the selection on the way in. Leaving a survey highlighted while
      // "New survey" fills the page suggests the form is editing that survey,
      // and the first thing it asks for is a name.
      setSelectedSurvey(null);
      forgetSurveyId();
      onAddSurvey();
    });
};

interface SurveyListProps {
  /** After a survey is picked, the open one included. */
  onSurveySelect: () => void;
  /** False on a page about no survey, such as Account settings: none is shown as open. */
  showSelected?: boolean;
  /** As soon as one is tapped, before any question about unsaved changes. */
  onPick?: () => void;
  /** Rows tall enough for a finger. */
  roomy?: boolean;
}

/** The surveys, each test copy under its own: in the sidebar, and behind the survey's name on a phone. */
const SurveyList: React.FC<SurveyListProps> = ({ onSurveySelect, showSelected = true, onPick, roomy = false }) => {
  const { surveys, selectedSurvey, isLoading, setSelectedSurvey } = useSurvey();
  const { isSurveyBusy } = useActivity();
  const { leave } = useLeave();

  const handleSurveyClick = (surveyId: string) => {
    const survey = surveys.find((s) => s.survey_id === surveyId);
    if (!survey) return;
    onPick?.();
    // Already on it: nothing to lose, unless onSurveySelect goes elsewhere, which asks itself.
    if (surveyId === selectedSurvey?.survey_id) return onSurveySelect();
    leave(() => {
      setSelectedSurvey(survey);
      onSurveySelect();
    });
  };

  if (isLoading) return <div className="px-5 py-4 text-sm text-gray-500 dark:text-gray-400">Loading…</div>;
  return (
    <div className="px-2.5 pb-3 pt-4">
      <div className="px-2 pb-1 text-sm font-medium text-gray-500 dark:text-gray-400">Surveys</div>
      {surveys.length === 0 ? (
        <div className="px-2 py-1.5 text-sm text-gray-500 dark:text-gray-400">No surveys yet.</div>
      ) : (
        <div className="space-y-px">
          {withCopies(surveys).map((survey) => {
            const copy = survey.test_copy;
            const nested = Boolean(copy && surveys.some((s) => s.survey_id === copy.of));
            // Account settings is not about any survey, so none is shown as open.
            const isSelected = showSelected && selectedSurvey?.survey_id === survey.survey_id;
            return (
              <button
                key={survey.survey_id}
                onClick={() => handleSurveyClick(survey.survey_id)}
                aria-current={isSelected ? 'true' : undefined}
                title={nested ? survey.survey_name : undefined}
                className={`${nested ? 'ml-4 w-[calc(100%-1rem)]' : 'w-full'} text-left ${roomy ? 'px-3 py-3' : 'px-2 py-1.5'} rounded-md text-sm transition-colors ${
                  isSelected
                    ? 'bg-white text-gray-900 shadow-xs ring-1 ring-gray-200 dark:bg-gray-800 dark:text-white dark:ring-gray-700'
                    : 'text-gray-600 hover:bg-gray-200/60 hover:text-gray-900 dark:text-gray-400 dark:hover:bg-gray-800/70 dark:hover:text-white'
                }`}
              >
                <div className="flex items-center gap-2">
                  <span className="font-medium truncate">{nested ? `Test ${copy?.number}` : survey.survey_name}</span>
                  {isSurveyBusy(survey.survey_id) && (
                    <span
                      className="relative flex h-2 w-2 flex-shrink-0"
                      title="Pulling or checking"
                      aria-label="Pulling or checking"
                    >
                      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-indigo-400 opacity-60" />
                      <span className="relative inline-flex h-2 w-2 rounded-full bg-indigo-500" />
                    </span>
                  )}
                  <span className="ml-auto flex-shrink-0">
                    <SampleChip survey={survey} />
                  </span>
                  <PermissionBadge permission={survey.permission} />
                </div>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};

export default SurveyList;
