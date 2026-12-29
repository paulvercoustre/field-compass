import React, { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { undoSuggestedChecks } from '../../services/suggestedChecksApi';
import { CheckCircleIcon, CloseIcon } from '../ui/icons';

const SEEN_KEY = 'fc.autoChecksSeen.';

const readSeen = (surveyId: string): string | null => {
  try {
    return localStorage.getItem(SEEN_KEY + surveyId);
  } catch {
    return null;
  }
};

const linkClass = 'font-medium text-indigo-700 hover:underline disabled:opacity-50 dark:text-indigo-300';

/**
 * Says so, on Submissions, when a new survey turned suggested checks on by
 * itself (backend/services/suggested_checks.py): what, from how many
 * submissions, where to review them, and Undo. A line where people already
 * look, never a pop-up; gone once dismissed. Viewers see nothing.
 */
const AutomaticChecksNotice: React.FC = () => {
  const setupContext = useSetup();
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const turnedOn = setupContext?.setup?.automatic_checks;
  if (!turnedOn || !selectedSurvey || selectedSurvey.permission === 'viewer') return null;
  const surveyId = selectedSurvey.survey_id;
  if (dismissed === turnedOn.at || readSeen(surveyId) === turnedOn.at) return null;

  const remember = () => {
    setDismissed(turnedOn.at);
    try {
      localStorage.setItem(SEEN_KEY + surveyId, turnedOn.at);
    } catch {
      // Then it is gone for this visit.
    }
  };

  const undo = async () => {
    setUndoing(true);
    setError(null);
    try {
      await undoSuggestedChecks(surveyId);
      setupContext?.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not turn the checks off.');
    } finally {
      setUndoing(false);
    }
  };

  const count = turnedOn.checks.length;
  return (
    <div
      role="status"
      className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-gray-200 bg-white px-6 py-2.5 text-[13px] dark:border-gray-800 dark:bg-gray-950"
    >
      <p className="flex min-w-0 items-center gap-2 text-gray-900 dark:text-white">
        <CheckCircleIcon className="h-4 w-4 flex-shrink-0 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
        <span>
          We turned on {count} {count === 1 ? 'check' : 'checks'} based on your first {turnedOn.submissions}{' '}
          submissions.
        </span>
      </p>
      {error && <span className="text-red-700 dark:text-red-300">{error}</span>}
      <div className="ml-auto flex items-center gap-4">
        <button
          type="button"
          className={linkClass}
          onClick={() => {
            remember();
            navigate({ view: 'settings', tab: 'quality' });
          }}
        >
          Review them
        </button>
        <button type="button" className={linkClass} onClick={undo} disabled={undoing}>
          {undoing ? 'Undoing…' : 'Undo'}
        </button>
        <button
          type="button"
          onClick={remember}
          aria-label="Dismiss"
          className="rounded p-0.5 text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
        >
          <CloseIcon className="h-4 w-4" />
        </button>
      </div>
    </div>
  );
};

export default AutomaticChecksNotice;
