import React from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { CheckIcon } from '../ui/icons';

type StepState = 'done' | 'current' | 'upcoming';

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

const Marker: React.FC<{ number: number; state: StepState }> = ({ number, state }) => (
  <span
    className={`flex h-5 w-5 flex-shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
      state === 'done'
        ? 'bg-emerald-700 text-white'
        : state === 'current'
          ? 'bg-indigo-600 text-white'
          : 'bg-gray-200 text-gray-600 dark:bg-gray-700 dark:text-gray-300'
    }`}
    aria-hidden="true"
  >
    {state === 'done' ? <CheckIcon className="h-3 w-3" /> : number}
  </span>
);

const linkClass = 'font-medium text-indigo-700 hover:underline dark:text-indigo-300';

/**
 * The first-run steps, along the top of every survey page until they are
 * done or hidden: where the survey is, and the one thing to do next. Viewers
 * can't do the steps, so they don't see them.
 */
const SetupSteps: React.FC = () => {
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
    current === 'kobo' ? (
      <button type="button" className={linkClass} onClick={() => navigate({ view: 'userSettings', tab: 'kobo' })}>
        Connect Kobo
      </button>
    ) : current === 'checks' ? (
      <button type="button" className={linkClass} onClick={() => navigate({ view: 'settings', tab: 'quality' })}>
        Turn on checks
      </button>
    ) : setup.has_submissions ? (
      <button
        type="button"
        className={linkClass}
        onClick={() => navigate({ view: 'dashboard', filters: { review: 'needs_review' } })}
      >
        Review one
      </button>
    ) : (
      <span className="text-gray-600 dark:text-gray-400">Waiting for submissions from Kobo</span>
    );

  return (
    <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b border-gray-200 bg-gray-50 px-6 py-2.5 text-[13px] dark:border-gray-800 dark:bg-gray-900">
      {/* On a phone, only where things stand: four steps don't fit on a line. */}
      <p className="font-medium text-gray-900 sm:hidden dark:text-white">
        Step {steps.indexOf(current) + 1} of 4: {NAMES[current]}
      </p>
      <ol aria-label="Setup" className="hidden flex-wrap items-center gap-x-6 gap-y-2 sm:flex">
        {steps.map((step, index) => {
          const state: StepState = done[step] ? 'done' : step === current ? 'current' : 'upcoming';
          return (
            <li
              key={step}
              aria-current={state === 'current' ? 'step' : undefined}
              className={`flex items-center gap-2 ${
                state === 'current' ? 'font-semibold text-gray-900 dark:text-white' : 'text-gray-600 dark:text-gray-400'
              }`}
            >
              <Marker number={index + 1} state={state} />
              {NAMES[step]}
              <span className="sr-only">{state === 'done' ? ' (done)' : ''}</span>
            </li>
          );
        })}
      </ol>
      <div className="ml-auto flex items-center gap-4">
        {action}
        <button
          type="button"
          onClick={hide}
          className="text-gray-600 hover:text-gray-900 hover:underline dark:text-gray-400 dark:hover:text-white"
        >
          Hide
        </button>
      </div>
    </div>
  );
};

export default SetupSteps;
