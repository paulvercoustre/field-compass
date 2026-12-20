import React from 'react';
import { useAuth } from '../../contexts/AuthContext';
import KoboConnection from '../kobo/KoboConnection';
import TrySampleSurvey from './TrySampleSurvey';
import { ArriveIcon, CheckCircleIcon, CheckIcon, FlagIcon, PhoneIcon } from '../ui/icons';

type StepState = 'done' | 'current' | 'upcoming';

const StepMarker: React.FC<{ number: number; state: StepState }> = ({ number, state }) => {
  const styles = {
    done: 'bg-emerald-700 text-white',
    current: 'bg-indigo-600 text-white',
    upcoming: 'bg-gray-200 text-gray-600 dark:bg-gray-700 dark:text-gray-300',
  }[state];
  return (
    <span
      className={`flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full text-xs font-semibold ${styles}`}
      aria-hidden="true"
    >
      {state === 'done' ? <CheckIcon className="h-3.5 w-3.5" /> : number}
    </span>
  );
};

const Step: React.FC<{
  number: number;
  state: StepState;
  title: string;
  text: string;
  children?: React.ReactNode;
}> = ({ number, state, title, text, children }) => (
  <li className="flex gap-4 py-5 first:pt-0 last:pb-0">
    <StepMarker number={number} state={state} />
    <div className="min-w-0 flex-1">
      <h2 className="pt-0.5 text-[15px] font-semibold text-gray-900 dark:text-white">
        {title}
        <span className="sr-only">{state === 'done' ? ' (done)' : state === 'current' ? ' (next step)' : ''}</span>
      </h2>
      <p className="mt-1 text-sm text-gray-600 dark:text-gray-400">{text}</p>
      {children && <div className="mt-3">{children}</div>}
    </div>
  </li>
);

const LOOP: Array<{ icon: React.ReactNode; text: string }> = [
  { icon: <PhoneIcon className="h-[18px] w-[18px]" />, text: 'Your team collects in Kobo' },
  { icon: <ArriveIcon className="h-[18px] w-[18px]" />, text: 'Submissions arrive here automatically' },
  { icon: <FlagIcon className="h-[18px] w-[18px]" />, text: 'Checks flag what looks wrong' },
  {
    icon: <CheckCircleIcon className="h-[18px] w-[18px]" />,
    text: 'Approve, reject or put on hold. Your decision is saved in Kobo too.',
  },
];

/** The four steps in a line, joined, so the order reads at a glance. */
const HowItWorks: React.FC = () => (
  <aside aria-labelledby="how-it-works" className="max-w-xs flex-[1_1_16rem] pt-1.5">
    <h2 id="how-it-works" className="mb-4 text-[15px] font-semibold text-gray-900 dark:text-white">
      How Field Compass works
    </h2>
    <ol>
      {LOOP.map(({ icon, text }, index) => (
        <li key={text} className="flex gap-3.5">
          <div className="flex flex-col items-center gap-1.5">
            <span className="flex h-9 w-9 flex-shrink-0 items-center justify-center rounded-full bg-indigo-50 text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-300">
              {icon}
            </span>
            {index < LOOP.length - 1 && (
              <span className="min-h-3.5 w-0.5 flex-1 bg-gray-200 dark:bg-gray-700" aria-hidden="true" />
            )}
          </div>
          <p
            className={`pt-2 text-sm font-medium text-gray-900 dark:text-white ${index < LOOP.length - 1 ? 'pb-5' : ''}`}
          >
            {text}
          </p>
        </li>
      ))}
    </ol>
  </aside>
);

/**
 * What a signed-in user with no surveys sees: the steps from here to a first
 * reviewed submission, the first one open, and how the whole thing works.
 * Connecting Kobo comes first because adding a survey reads the form from
 * Kobo. Once there is a survey, the steps carry on along the top of its pages
 * (SetupSteps).
 */
const SetupChecklist: React.FC<{ onAddSurvey: () => void }> = ({ onAddSurvey }) => {
  const { user } = useAuth();
  const connected = Boolean(user?.has_kobo_api_key);

  return (
    <div className="h-full overflow-y-auto bg-white dark:bg-gray-950">
      <div className="mx-auto flex max-w-5xl flex-wrap items-start gap-x-12 gap-y-10 px-6 py-10 lg:px-12">
        <section className="flex min-w-0 max-w-2xl flex-[1_1_28rem] flex-col gap-5">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-gray-900 dark:text-white">
              Set up your first survey
            </h1>
            <p className="mt-1 text-sm text-gray-600 dark:text-gray-400">
              About five minutes. You’ll need your KoboToolbox account.
            </p>
          </div>

          <ol className="divide-y divide-gray-200 rounded-xl border border-gray-200 bg-white px-6 py-5 dark:divide-gray-800 dark:border-gray-800 dark:bg-gray-900">
            <Step
              number={1}
              state={connected ? 'done' : 'current'}
              title="Connect Kobo"
              text="The key lets Field Compass read your submissions."
            >
              <KoboConnection />
            </Step>
            <Step
              number={2}
              state={connected ? 'current' : 'upcoming'}
              title="Add a survey"
              text="Pick it from your Kobo projects. Its submissions start arriving straight away."
            >
              {connected && (
                <button
                  type="button"
                  onClick={onAddSurvey}
                  className="h-9 rounded-lg bg-indigo-600 px-4 text-sm font-semibold text-white shadow-xs hover:bg-indigo-500"
                >
                  Add a survey
                </button>
              )}
            </Step>
            <Step
              number={3}
              state="upcoming"
              title="Turn on checks"
              text="We suggest some from your form, and show what each would flag."
            />
            <Step
              number={4}
              state="upcoming"
              title="Review your first submission"
              text="See what looks wrong, and decide."
            />
          </ol>
          <TrySampleSurvey />
        </section>
        <HowItWorks />
      </div>
    </div>
  );
};

export default SetupChecklist;
