import { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { undoSuggestedChecks } from '../../services/suggestedChecksApi';
import type { Notice } from './NoticeLine';

const SEEN_KEY = 'fc.autoChecksSeen.';

const readSeen = (surveyId: string): string | null => {
  try {
    return localStorage.getItem(SEEN_KEY + surveyId);
  } catch {
    return null;
  }
};

/**
 * Says so when a new survey turned suggested checks on by itself
 * (backend/services/suggested_checks.py): what, from how many submissions,
 * where to review them, and Undo. Gone once dismissed. Viewers see nothing.
 */
export const useAutomaticChecksNotice = (): Notice | null => {
  const setupContext = useSetup();
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [failed, setFailed] = useState<{ at: string; text: string } | null>(null);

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
    setFailed(null);
    try {
      await undoSuggestedChecks(surveyId);
      setupContext?.refresh();
    } catch (err) {
      setFailed({ at: turnedOn.at, text: err instanceof Error ? err.message : 'Could not turn the checks off.' });
    } finally {
      setUndoing(false);
    }
  };

  const count = turnedOn.checks.length;
  const checks = `${count} ${count === 1 ? 'check' : 'checks'}`;
  return {
    id: 'automatic-checks',
    tone: 'done',
    text: `We turned on ${checks} based on your first ${turnedOn.submissions} submissions.`,
    short: `${checks} on`,
    error: failed?.at === turnedOn.at ? failed.text : null,
    actions: [
      {
        label: 'Review them',
        onClick: () => {
          remember();
          navigate({ view: 'settings', tab: 'quality' });
        },
      },
      { label: undoing ? 'Undoing…' : 'Undo', onClick: () => void undo(), disabled: undoing },
    ],
    onDismiss: remember,
  };
};
