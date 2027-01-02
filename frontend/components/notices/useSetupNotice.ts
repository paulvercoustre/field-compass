import { useNavigation } from '../../contexts/NavigationContext';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import type { Notice } from './NoticeLine';

type Step = 'kobo' | 'survey' | 'checks' | 'review';

const NAMES: Record<Step, string> = {
  kobo: 'Connect Kobo',
  survey: 'Add a survey',
  checks: 'Turn on checks',
  review: 'Review your first submission',
};
const STEPS: Step[] = ['kobo', 'survey', 'checks', 'review'];
// A sample survey or a test copy works without Kobo, which comes once it has been tried.
const SAMPLE_STEPS: Step[] = ['survey', 'checks', 'review', 'kobo'];

/**
 * The first-run step to do next, until all are done or hidden. Viewers can't
 * do the steps, so they don't see them.
 */
export const useSetupNotice = (): Notice | null => {
  const setupContext = useSetup();
  const { selectedSurvey } = useSurvey();
  const { navigate } = useNavigation();
  if (!setupContext?.setup || !selectedSurvey || selectedSurvey.permission === 'viewer') return null;
  const { setup, hidden, hide } = setupContext;
  const done: Record<Step, boolean> = {
    kobo: setup.kobo_connected,
    survey: true,
    checks: setup.checks_on,
    review: setup.decided,
  };
  const steps = selectedSurvey.is_sample ? SAMPLE_STEPS : STEPS;
  const current = steps.find((step) => !done[step]);
  if (hidden || !current) return null;

  const action =
    current === 'kobo'
      ? { label: 'Connect', onClick: () => navigate({ view: 'userSettings', tab: 'kobo' }) }
      : current === 'checks'
        ? { label: 'Choose checks', onClick: () => navigate({ view: 'settings', tab: 'quality' }) }
        : setup.has_submissions
          ? {
              label: 'Review one',
              onClick: () => navigate({ view: 'dashboard', filters: { review: 'needs_review' } }),
            }
          : null;
  const step = `Step ${steps.indexOf(current) + 1} of ${steps.length}`;
  return {
    id: 'setup',
    tone: 'next',
    text: action
      ? `${step}: ${NAMES[current].toLowerCase().replace('kobo', 'Kobo')}`
      : `${step}: waiting for submissions from Kobo`,
    short: action ? (current === 'review' ? 'First review' : NAMES[current]) : 'Waiting for submissions',
    actions: action ? [action] : [],
    onDismiss: hide,
    dismissLabel: 'Hide the setup steps',
  };
};
