import { useState } from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSurvey } from '../../contexts/SurveyContext';
import type { Notice } from './NoticeLine';

const SEEN_KEY = 'fc.testCopySeen.';

const readSeen = (surveyId: string): boolean => {
  try {
    return localStorage.getItem(SEEN_KEY + surveyId) === '1';
  } catch {
    return false;
  }
};

/** On a test copy: where what the test found is listed, which is what the copy was made for. */
export const useTestCopyNotice = (): Notice | null => {
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  const [dismissed, setDismissed] = useState<string | null>(null);
  if (!selectedSurvey?.test_copy) return null;
  const surveyId = selectedSurvey.survey_id;
  if (dismissed === surveyId || readSeen(surveyId)) return null;
  return {
    id: 'test-copy',
    tone: 'next',
    text: 'Your form was tested with simulated interviews.',
    short: 'Form tested',
    actions: [{ label: 'See what to fix', onClick: () => navigate({ view: 'form', tab: 'check' }) }],
    onDismiss: () => {
      setDismissed(surveyId);
      try {
        localStorage.setItem(SEEN_KEY + surveyId, '1');
      } catch {
        // Then it is gone for this visit.
      }
    },
  };
};
