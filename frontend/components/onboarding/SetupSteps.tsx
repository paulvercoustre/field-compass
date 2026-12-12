import React from 'react';
import { useNavigation } from '../../contexts/NavigationContext';
import { useSetup } from '../../contexts/SetupContext';
import { useSurvey } from '../../contexts/SurveyContext';
import { CheckIcon } from '../ui/icons';

type StepState = 'done' | 'current' | 'upcoming';

const STEPS = ['Connect Kobo', 'Add a survey', 'Turn on checks', 'Review your first submission'] as const;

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
  const done = [setup.kobo_connected, true, setup.checks_on, setup.decided];
  if (hidden || done.every(Boolean)) return null;
  const current = done.indexOf(false);

  const action =
    current === 0 ? (
      <button type="button" className={linkClass} onClick={() => navigate({ view: 'userSettings', tab: 'kobo' })}>
        Connect Kobo
      </button>
    ) : current === 2 ? (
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
        Step {current + 1} of 4: {STEPS[current]}
      </p>
      <ol aria-label="Setup" className="hidden flex-wrap items-center gap-x-6 gap-y-2 sm:flex">
        {STEPS.map((name, index) => {
          const state: StepState = done[index] ? 'done' : index === current ? 'current' : 'upcoming';
          return (
            <li
              key={name}
              aria-current={state === 'current' ? 'step' : undefined}
              className={`flex items-center gap-2 ${
                state === 'current' ? 'font-semibold text-gray-900 dark:text-white' : 'text-gray-600 dark:text-gray-400'
              }`}
            >
              <Marker number={index + 1} state={state} />
              {name}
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
